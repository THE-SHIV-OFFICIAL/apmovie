import logging
import aiohttp
from info import TMDB_API_KEY

logger = logging.getLogger(__name__)


async def get_tmdb_poster(query, filename=None):
    """Find the correct, most recent TMDB match and its Hindi/English artwork."""
    from util.movie_display import clean_title, select_movie, poster_variants
    if not TMDB_API_KEY:
        return None
    title, year = clean_title(query, filename)
    if not title:
        return None
    params = {"api_key": TMDB_API_KEY, "query": title, "include_adult": "false"}
    if year:
        params["year"] = year
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get("https://api.themoviedb.org/3/search/multi", params=params, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                if resp.status != 200:
                    return None
                data = await resp.json()
            result = select_movie(data.get("results") or [], title, year)
            # TMDB's multi search occasionally hides exact releases behind page 1.
            if not result:
                for media_type in ("movie", "tv"):
                    specific = {**params, "page": 1}
                    if media_type == "tv":
                        specific.pop("year", None)
                        if year:
                            specific["first_air_date_year"] = year
                    async with session.get(f"https://api.themoviedb.org/3/search/{media_type}", params=specific, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                        if resp.status == 200:
                            candidates = await resp.json()
                            result = select_movie([{**r, "media_type": media_type} for r in candidates.get("results", [])], title, year)
                    if result:
                        break
            if not result:
                return None
            primary = result.get("poster_path")
            poster_paths = [primary]
            image_params = {"api_key": TMDB_API_KEY, "include_image_language": "hi,en,null"}
            async with session.get(f"https://api.themoviedb.org/3/{result['media_type']}/{result['id']}/images", params=image_params, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                if resp.status == 200:
                    images = await resp.json()
                    poster_paths = poster_variants(images.get("posters") or [], primary)
    except Exception as e:
        logger.error(f"TMDB error: {e}")
        return None
    rating = result.get("vote_average")
    posters = [f"https://image.tmdb.org/t/p/w780{path}" for path in poster_paths if path]
    return {
        "title": result.get("title") or result.get("name") or title,
        "poster": posters[0] if posters else None,
        "posters": posters,
        "backdrop": f"https://image.tmdb.org/t/p/w1280{result['backdrop_path']}" if result.get("backdrop_path") else None,
        "rating": round(float(rating), 1) if rating is not None else None,
        "votes": result.get("vote_count") or 0,
        "year": (result.get("release_date") or result.get("first_air_date") or "")[:4],
        "overview": result.get("overview") or "",
        "tmdb_url": f"https://www.themoviedb.org/{result['media_type']}/{result['id']}",
        "tmdb_id": result.get("id"),
        "media_type": result.get("media_type"),
        # facts the Movie API uses to tell anime / cartoon / kdrama apart
        "genre_ids": result.get("genre_ids") or [],
        "original_language": result.get("original_language"),
        "origin_country": result.get("origin_country") or [],
    }
