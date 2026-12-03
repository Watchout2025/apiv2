
import re
import httpx

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response

app = FastAPI(title="Netout Stream API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["https://netout.pages.dev"],
    allow_credentials=False,
    allow_methods=["GET", "OPTIONS"],
    allow_headers=["*"],
)

UPSTREAM = "https://stream.hls.lol/mbox"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/158.0.0.0 Safari/537.36"
    ),
    "Accept": (
        "text/html,application/xhtml+xml,application/xml;"
        "q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8"
    ),
    "Accept-Language": "en-US,en;q=0.9,hi;q=0.8",
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
}


def validate(tmdb_id, media_type):
    if not re.fullmatch(r"\d+", tmdb_id):
        raise HTTPException(400, "Invalid TMDB ID")

    if media_type not in ("movie", "tv"):
        raise HTTPException(400, "Invalid media type")


async def upstream_request(tmdb_id, media_type):
    async with httpx.AsyncClient(
        timeout=30,
        follow_redirects=True
    ) as client:
        return await client.get(
            UPSTREAM,
            params={
                "tmdbId": tmdb_id,
                "type": media_type
            },
            headers=HEADERS
        )


@app.get("/")
async def health():
    return {"status": "online", "service": "Netout Stream API"}


@app.get("/mbox")
async def get_stream(
    tmdbId: str = Query(...),
    type: str = Query(...)
):
    validate(tmdbId, type)

    try:
        response = await upstream_request(tmdbId, type)

        return Response(
            content=response.content,
            status_code=response.status_code,
            media_type=response.headers.get(
                "content-type", "application/json"
            ),
            headers={"Cache-Control": "no-store"}
        )

    except httpx.RequestError as error:
        raise HTTPException(502, str(error))


@app.get("/debug/mbox")
async def debug_stream(
    tmdbId: str = Query(...),
    type: str = Query(...)
):
    validate(tmdbId, type)

    try:
        response = await upstream_request(tmdbId, type)

        try:
            data = response.json()
        except ValueError:
            data = None

        tracks = []

        if isinstance(data, dict):
            for track in data.get("tracks", []):
                url = track.get("url", "")

                from urllib.parse import urlparse
                host = urlparse(url).hostname if url else None

                tracks.append({
                    "id": track.get("id"),
                    "kind": track.get("kind"),
                    "quality": track.get("quality"),
                    "lang": track.get("lang"),
                    "mode": track.get("mode"),
                    "host": host
                })

        return {
            "upstream_status": response.status_code,
            "upstream_final_url": str(response.url),
            "upstream_headers": {
                key: response.headers.get(key)
                for key in [
                    "content-type",
                    "server",
                    "via",
                    "location",
                    "cache-control",
                    "cf-ray"
                ]
                if response.headers.get(key)
            },
            "response_is_json": data is not None,
            "server": data.get("server") if isinstance(data, dict) else None,
            "expiresAt": data.get("expiresAt") if isinstance(data, dict) else None,
            "tracks": tracks,
            "raw_response_preview": (
                response.text[:1000]
            )
        }

    except httpx.RequestError as error:
        raise HTTPException(502, str(error))
