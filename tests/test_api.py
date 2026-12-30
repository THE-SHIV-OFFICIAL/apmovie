import asyncio
import os
import random
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from aiohttp.test_utils import TestClient, TestServer

os.environ.update(API_ID='12345', API_HASH='test', BOT_TOKEN='12345:test',
                  DATABASE_URI='mongodb://localhost', API_DATABASE_URI='mongodb://localhost',
                  API_FREE_MODE='False', API_SEARCH_CACHE_TTL='30')

from database.api_db import ApiDB
from plugins import web_server, route
from util.stream_plan import plan_chunks, parse_range, MAX_CHUNK


class Ranges(unittest.TestCase):
    def test_probes(self):
        self.assertEqual(list(plan_chunks(0, 1)), [(0, 4096)])
        self.assertEqual(parse_range('bytes=-3', 10), (7, 9))
        self.assertEqual(parse_range('bytes=3-', 10), (3, 9))
        for bad in ['bytes=1', 'bytes=2-1', 'bytes=9-10,11-12', 'bytes=-0', 'bytes=10-']:
            self.assertIsNone(parse_range(bad, 10))

    def test_alignment(self):
        rng = random.Random(7)
        for _ in range(5000):
            start = rng.randrange(8 * MAX_CHUNK)
            end = start + rng.randrange(4 * MAX_CHUNK)
            pos = start
            for offset, size in plan_chunks(start, end):
                self.assertEqual(offset % size, 0)
                self.assertEqual(MAX_CHUNK % size, 0)
                self.assertEqual(size % 4096, 0)
                self.assertEqual(max(start, offset), pos)
                pos = offset + size
            self.assertGreater(pos, end)


class Catalog(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db = ApiDB('mongodb://localhost', 'offline')
        self.addCleanup(self.db._client.close)
        movies = self.db.movies = MagicMock()
        self.read = movies.find.return_value.sort.return_value.skip.return_value.limit.return_value.to_list = AsyncMock(return_value=[{'_id': '1'}])
        movies.count_documents = AsyncMock(return_value=1)

    async def test_shared_read(self):
        results = await asyncio.gather(*(self.db.search_movies('Test') for _ in range(100)))
        self.assertEqual(results[0], await self.db.search_movies('test'))
        self.read.assert_awaited_once()
        self.db.movies.count_documents.assert_awaited_once()
        await self.db.search_movies('Test', page=2)
        self.assertEqual(self.read.await_count, 2)
        self.db.movies.count_documents.assert_awaited_once()

    async def test_concurrent_edit(self):
        started, finish = asyncio.Event(), asyncio.Event()

        async def delayed(length):
            started.set()
            await finish.wait()
            return []

        self.read.side_effect = delayed
        task = asyncio.create_task(self.db.search_movies('test'))
        await asyncio.wait_for(started.wait(), 2)
        self.db._invalidate_catalog()
        finish.set()
        await task
        await self.db.search_movies('test')
        self.assertEqual(self.read.await_count, 2)
        self.assertEqual(self.db.movies.count_documents.await_count, 2)


class HTTP(unittest.IsolatedAsyncioTestCase):
    async def test_free_search(self):
        movie = {'_id': '1234567890abcdef', 'name': 'Sample'}
        with patch('plugins.api_routes.API_FREE_MODE', True), patch(
                'plugins.api_routes.api_db.search_movies', AsyncMock(return_value=([movie], 1))):
            async with TestClient(TestServer(await web_server())) as client:
                response = await client.get('/api/v1/movies?q=sample')
                self.assertEqual(response.status, 200)
                self.assertEqual(response.headers['X-API-Mode'], 'free')
                self.assertEqual((await response.json())['results'][0]['name'], 'Sample')

    async def test_disconnect(self):
        streamer = route.ByteStreamer(None)
        streamer.generate_media_session = AsyncMock()
        streamer.get_location = AsyncMock()
        async def fetch(session, state, offset, size, msg_id):
            return bytes(size)
        streamer._get_chunk = fetch
        with patch.dict(route.work_loads, {0: 0}):
            chunks = streamer.yield_range(None, 0, 0, 8 * MAX_CHUNK)
            await anext(chunks)
            await anext(chunks)
            await chunks.aclose()
            self.assertEqual(route.work_loads[0], 0)

    async def test_stream(self):
        file = SimpleNamespace(unique_id='abcdefghi', file_size=10, file_name='demo.mp4', mime_type='video/mp4')
        streamer = MagicMock()
        streamer.get_file_properties = AsyncMock(return_value=file)

        async def read(fid, index, start, end, msg_id):
            yield b'0123456789'[start:end+1]

        streamer.yield_range.side_effect = read
        with patch.dict(route.multi_clients, {0: 'test'}), patch.dict(route.work_loads, {0: 0}), \
                patch.dict(route.class_cache, {'test': streamer}), patch.object(route, 'log_api_media_event') as log:
            async with TestClient(TestServer(await web_server())) as client:
                self.assertEqual((await client.get('/api/v1')).status, 200)
                self.assertEqual((await client.get('/api/v1/movies')).status, 401)
                self.assertEqual((await client.get('/badbad1')).status, 403)
                self.assertEqual((await client.head('/abcdef1')).status, 200)
                self.assertEqual((await client.get('/abcdef1', headers={'Range': 'bytes=11-'})).status, 416)
                streamer.yield_range.assert_not_called()
                log.assert_not_called()
                resp = await client.get('/abcdef1', headers={'Range': 'bytes=2-5'})
                self.assertEqual(resp.status, 206)
                self.assertEqual(await resp.read(), b'2345')
                self.assertEqual(resp.headers['Content-Range'], 'bytes 2-5/10')
