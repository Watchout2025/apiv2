
import httpx

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response

app = FastAPI(title="FrameXTV API Proxy")

ALLOWED_ORIGINS = [
    "https://netout.pages.dev",
    "https://vidout.pages.dev",
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET", "OPTIONS"],
    allow_headers=["*"],
)

UPSTREAM_URL = "https://api.framextv.tech/api/stream"

UPSTREAM_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/158.0.0.0 Safari/537.36",
    "Accept": "application/json",
    "Referer": "https://framextv.cc/",
}


@app.get("/")
async def home():
    return {
        "status": "online",
        "service": "FrameXTV API Proxy",
        "endpoint": "/api/resolve"
    }


@app.get("/api/resolve")
async def resolve(
    request: Request,
    type: str = Query(...),
    id: str = Query(...),
    provider: str = Query(...),
    codecs: str = Query(...)
):
    origin = request.headers.get("origin")

    if origin not in ALLOWED_ORIGINS:
        raise HTTPException(
            status_code=403,
            detail="Origin not allowed"
        )

    params = {
        "type": type,
        "id": id,
        "provider": provider,
        "codecs": codecs
    }

    try:
        async with httpx.AsyncClient(
            timeout=30,
            follow_redirects=True
        ) as client:

            upstream = await client.get(
                UPSTREAM_URL,
                params=params,
                headers=UPSTREAM_HEADERS
            )

        return Response(
            content=upstream.content,
            status_code=upstream.status_code,
            media_type=upstream.headers.get(
                "content-type",
                "application/json"
            ),
            headers={
                "Cache-Control": "no-store"
            }
        )

    except httpx.TimeoutException:
        raise HTTPException(
            status_code=504,
            detail="FrameXTV API timed out"
        )

    except httpx.RequestError as error:
        raise HTTPException(
            status_code=502,
            detail=f"FrameXTV connection failed: {str(error)}"
        )


@app.get("/health")
async def health():
    return {
        "status": "online",
        "service": "FrameXTV API Proxy"
    }
