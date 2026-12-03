
import os
import re

import httpx
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response

app = FastAPI(title="Stream API Proxy")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "https://netout.pages.dev",
    ],
    allow_credentials=False,
    allow_methods=["GET", "OPTIONS"],
    allow_headers=["*"],
)

UPSTREAM = "https://stream.hls.lol/mbox"

BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/158.0.0.0 Safari/537.36"
    ),
    "Accept": (
        "text/html,application/xhtml+xml,application/xml;"
        "q=0.9,image/avif,image/webp,image/apng,"
        "*/*;q=0.8"
    ),
    "Accept-Language": "en-US,en;q=0.9,hi;q=0.8",
    "Upgrade-Insecure-Requests": "1",
    "Referer": "https://stream.hls.lol/",
}


@app.get("/")
async def health():
    return {
        "status": "online",
        "service": "Stream API Proxy",
    }


@app.get("/mbox")
async def get_stream(
    tmdbId: str = Query(...),
    type: str = Query(...)
):
    if not re.fullmatch(r"\d+", tmdbId):
        raise HTTPException(400, "Invalid TMDB ID")

    if type not in ("movie", "tv"):
        raise HTTPException(400, "Invalid media type")

    params = {
        "tmdbId": tmdbId,
        "type": type,
    }

    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(30.0),
            follow_redirects=True,
        ) as client:

            upstream = await client.get(
                UPSTREAM,
                params=params,
                headers=BROWSER_HEADERS,
            )

        return Response(
            content=upstream.content,
            status_code=upstream.status_code,
            media_type=upstream.headers.get(
                "content-type",
                "application/json"
            ),
            headers={
                "Cache-Control": "no-store",
            },
        )

    except httpx.TimeoutException:
        raise HTTPException(
            504,
            "Upstream API timed out"
        )

    except httpx.RequestError as error:
        raise HTTPException(
            502,
            f"Upstream API connection failed: {str(error)}"
        )
