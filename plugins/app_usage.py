"""Authenticated, anonymous Movie Box counters. No titles, usernames or IPs."""
import hmac
import os
import re
from datetime import datetime, timedelta, timezone

from aiohttp import web
from database.api_db import api_db

routes = web.RouteTableDef()
IST = timezone(timedelta(hours=5, minutes=30))
indexed = False


def authorize(request, key):
    secret = os.environ.get(key, "")
    supplied = request.headers.get("Authorization", "")
    if not secret or not hmac.compare_digest(supplied.encode(), ("Bearer " + secret).encode()):
        raise web.HTTPUnauthorized()


def record(data, now):
    if not isinstance(data, dict):
        raise web.HTTPBadRequest()
    kind, visitor, event = (data.get(k) for k in ("kind", "visitor", "event"))
    seconds = data.get("seconds", 0)
    if kind not in ("download", "play", "open") or not all(
            isinstance(v, str) and re.fullmatch(r"[a-f0-9]{32}", v) for v in (visitor, event)):
        raise web.HTTPBadRequest()
    if type(seconds) is not int or (kind == "play" and not 1 <= seconds <= 86400):
        raise web.HTTPBadRequest()
    day = now.astimezone(IST).date().isoformat()
    if kind == "open":
        event = visitor
    return (f"{day}/{kind}/{visitor}/{event}", {"kind": kind, "day": day, "visitor": visitor,
            "expires": now + timedelta(days=32)}, seconds if kind == "play" else 0)


@routes.post("/internal/moviebox/event")
async def ingest(request):
    global indexed
    authorize(request, "MB_STATS_WRITE")
    if not request.content_length or request.content_length > 512:
        raise web.HTTPBadRequest()
    try:
        data = await request.json()
    except ValueError:
        raise web.HTTPBadRequest()
    key, fields, seconds = record(data, datetime.now(timezone.utc))
    col = api_db.db.moviebox_usage
    if not indexed:
        await col.create_index("expires", expireAfterSeconds=0)
        await col.create_index("day")
        indexed = True
    await col.update_one({"_id": key}, {"$setOnInsert": fields, "$max": {"seconds": seconds}}, upsert=True)
    return web.Response(status=204)


@routes.get("/internal/moviebox/report")
async def report(request):
    authorize(request, "MB_STATS_READ")
    today = datetime.now(IST).date()
    days = int(request.query.get("days","1")) if request.query.get("days") in ("7","30") else 1
    start = (today - timedelta(days=days-1)).isoformat()
    pipeline = [
        {"$match": {"day": {"$gte": start, "$lte": today.isoformat()}}},
        {"$group": {"_id": {"kind": "$kind", "visitor": "$visitor"},
                    "count": {"$sum": 1}, "time": {"$sum": "$seconds"}}},
        {"$group": {"_id": "$_id.kind", "unique": {"$sum": 1},
                    "count": {"$sum": "$count"}, "seconds": {"$sum": "$time"}}}]
    results = {row["_id"]: row async for row in api_db.db.moviebox_usage.aggregate(pipeline)}
    return web.json_response({"days": days, "through": today.isoformat(), "results": results},
                             headers={"Cache-Control":"no-store"})
