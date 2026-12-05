
import os
import httpx
from fastapi import FastAPI, Request, Response, HTTPException
from fastapi.middleware.cors import CORSMiddleware

app = FastAPI()

# Allowed frontend origins
ALLOWED_ORIGINS = [
    "https://netout.pages.dev",
    "https://vidout.pages.dev",
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET", "HEAD", "OPTIONS"],
    allow_headers=["*"],
)

UPSTREAM_URL = (
    "https://gzip.rousav.tech/"
    "tvshows/035fbf3a267480d0b245/index.m3u8"
)

UPSTREAM_HEADERS = {
    "Accept": "*/*",
    "Accept-Encoding": "gzip, deflate, br, zstd",
    "Accept-Language": "en-US,en;q=0.9,hi;q=0.8",
    "Origin": "https://vidbolt.xyz",
    "Referer": "https://vidbolt.xyz/",
    "Priority": "u=1, i",
    "Sec-CH-UA": (
        '"Chromium";v="158", '
        '"Not.A/Brand";v="24", '
        '"Google Chrome";v="158"'
    ),
    "Sec-CH-UA-Mobile": "?0",
    "Sec-CH-UA-Platform": '"Windows"',
    "Sec-Fetch-Dest": "empty",
    "Sec-Fetch-Mode": "cors",
    "Sec-Fetch-Site": "cross-site",
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/158.0.0.0 Safari/537.36"
    ),
}

@app.get("/health")
async def health():
    return {"status": "ok"}

@app.api_route("/proxy", methods=["GET", "HEAD"])
async def proxy(request: Request):

    headers = UPSTREAM_HEADERS.copy()

    try:
        async with httpx.AsyncClient(
            timeout=30,
            follow_redirects=False
        ) as client:

            upstream = await client.request(
                method=request.method,
                url=UPSTREAM_URL,
                headers=headers,
                params=request.query_params,
            )

        response_headers = {}

        for key in [
            "content-type",
            "cache-control",
            "content-range",
            "accept-ranges",
            "etag",
            "last-modified",
        ]:
            if key in upstream.headers:
                response_headers[key] = upstream.headers[key]

        return Response(
            content=upstream.content if request.method != "HEAD" else b"",
            status_code=upstream.status_code,
            headers=response_headers,
        )

    except httpx.TimeoutException:
        raise HTTPException(
            status_code=504,
            detail="Upstream request timed out"
        )

    except httpx.RequestError as e:
        raise HTTPException(
            status_code=502,
            detail=f"Upstream connection failed: {str(e)}"
        )
