
import httpx

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response

app = FastAPI(title="VidBolt API Proxy")

# Allow browser access from Netout
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["GET", "OPTIONS"],
    allow_headers=["*"],
)

UPSTREAM_URL = "https://vidbolt.xyz/api/resolve"

UPSTREAM_PARAMS = {
    "type": "movie",
    "id": "1007757",
    "only": "orion"
}

UPSTREAM_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/158.0.0.0 Safari/537.36",
    "Accept": "application/json",
    "Referer": "https://vidbolt.xyz/",
}


@app.get("/")
async def home():
    try:
        async with httpx.AsyncClient(
            timeout=30,
            follow_redirects=True
        ) as client:

            upstream = await client.get(
                UPSTREAM_URL,
                params=UPSTREAM_PARAMS,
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
            detail="VidBolt API timed out"
        )

    except httpx.RequestError as error:
        raise HTTPException(
            status_code=502,
            detail=f"VidBolt connection failed: {str(error)}"
        )


@app.get("/health")
async def health():
    return {
        "status": "online",
        "service": "VidBolt API Proxy"
    }
