import time
import logging
from contextlib import asynccontextmanager
from typing import Optional

import httpx
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

logger = logging.getLogger("proxy")

UPSTREAM_URL = "https://vidbolt.xyz/api/resolve"
UPSTREAM_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/158.0.0.0 Safari/537.36",
    "Accept": "application/json",
    "Referer": "https://vidbolt.xyz/",
}
ALLOWED_ORIGINS = ["*"]  # tighten to your frontend origin when you can
CACHE_TTL = 60  # seconds
CACHE_MAX = 1000

_cache: dict[tuple, tuple[float, dict]] = {}


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.client = httpx.AsyncClient(
        timeout=httpx.Timeout(15.0, connect=5.0),
        follow_redirects=True,
        headers=UPSTREAM_HEADERS,
    )
    yield
    await app.state.client.aclose()


app = FastAPI(title="VidBolt API Proxy", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET"],
    allow_headers=["*"],
)


@app.get("/")
async def resolve(
    id: str = Query(..., pattern=r"^\d{1,10}$"),
    type: str = Query(..., pattern=r"^(movie|tv)$"),
    only: Optional[str] = Query(None, pattern=r"^[a-z0-9_-]{1,32}$"),
):
    params = {"type": type, "id": id}
    if only:
        params["only"] = only

    key = tuple(sorted(params.items()))
    hit = _cache.get(key)
    if hit and time.monotonic() - hit[0] < CACHE_TTL:
        return JSONResponse(hit[1], headers={"X-Cache": "HIT"})

    try:
        r = await app.state.client.get(UPSTREAM_URL, params=params)
    except httpx.TimeoutException:
        raise HTTPException(504, "Upstream timed out")
    except httpx.RequestError as e:
        logger.warning("Upstream connection error: %r", e)
        raise HTTPException(502, "Upstream connection failed")

    if r.status_code != 200:
        raise HTTPException(502, f"Upstream returned {r.status_code}")

    try:
        data = r.json()
    except ValueError:
        raise HTTPException(502, "Upstream returned invalid JSON")

    if len(_cache) >= CACHE_MAX:
        _cache.clear()  # crude eviction; use cachetools.TTLCache for better
    _cache[key] = (time.monotonic(), data)
    return JSONResponse(data, headers={"X-Cache": "MISS"})


@app.get("/health")
async def health():
    return {"status": "online", "service": "VidBolt API Proxy"}
