
import os
import re
from urllib.parse import urljoin, urlparse, quote

import httpx
from fastapi import FastAPI, Request, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response, StreamingResponse

app = FastAPI()

# --------------------------------------------------
# CONFIGURATION
# --------------------------------------------------

UPSTREAM_URL = (
    "https://gzip.rousav.tech/"
    "tvshows/035fbf3a267480d0b245/index.m3u8"
)

UPSTREAM_HOST = "gzip.rousav.tech"

# Add additional legitimate CDN hosts here through
# Render environment variable if the manifest uses them.
ALLOWED_HOSTS = {
    host.strip().lower()
    for host in os.getenv(
        "UPSTREAM_ALLOWED_HOSTS",
        UPSTREAM_HOST
    ).split(",")
    if host.strip()
}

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
    expose_headers=[
        "Content-Length",
        "Content-Range",
        "Accept-Ranges",
    ],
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

TIMEOUT = httpx.Timeout(30.0, read=60.0)


# --------------------------------------------------
# URL VALIDATION
# --------------------------------------------------

def validate_url(url):
    parsed = urlparse(url)

    if parsed.scheme not in ("http", "https"):
        raise HTTPException(403, "Invalid URL scheme")

    if not parsed.hostname:
        raise HTTPException(403, "Invalid hostname")

    hostname = parsed.hostname.lower()

    if hostname not in ALLOWED_HOSTS:
        raise HTTPException(403, "Upstream host not allowed")

    if parsed.port and parsed.port not in (80, 443):
        raise HTTPException(403, "Invalid port")

    if parsed.username or parsed.password:
        raise HTTPException(403, "Invalid URL credentials")

    return url


# --------------------------------------------------
# OPEN UPSTREAM WITH SAFE REDIRECT HANDLING
# --------------------------------------------------

async def open_upstream(client, method, url, headers):
    url = validate_url(url)

    for _ in range(6):
        upstream_request = client.build_request(
            method,
            url,
            headers=headers
        )

        upstream = await client.send(
            upstream_request,
            stream=True
        )

        if upstream.status_code not in (301, 302, 303, 307, 308):
            return upstream

        location = upstream.headers.get("location")
        await upstream.aclose()

        if not location:
            raise HTTPException(502, "Invalid upstream redirect")

        url = validate_url(urljoin(url, location))

    raise HTTPException(502, "Too many redirects")


# --------------------------------------------------
# BUILD RENDER PROXY URL
# --------------------------------------------------

def make_proxy_url(request, target):
    return (
        str(request.base_url).rstrip("/")
        + "/proxy?url="
        + quote(target, safe="")
    )


# --------------------------------------------------
# REWRITE HLS PLAYLIST
# --------------------------------------------------

URI_PATTERN = re.compile(
    r'(\bURI\s*=\s*)(?:"([^"]*)"|([^,\s]*))',
    re.IGNORECASE
)


def rewrite_playlist(content, base_url, request):

    text = content.decode("utf-8-sig")

    def rewrite_url(url):
        url = url.strip()

        if not url:
            return url

        # Do not rewrite DRM-specific or inline data URIs.
        if url.lower().startswith(("data:", "skd:", "urn:")):
            return url

        target = urljoin(base_url, url)

        parsed = urlparse(target)

        if parsed.scheme not in ("http", "https"):
            return url

        try:
            validate_url(target)
        except HTTPException:
            # Do not expose an unapproved host through
            # this proxy. Configure its hostname first.
            raise HTTPException(
                403,
                f"Playlist references an unapproved host: {parsed.hostname}"
            )

        return make_proxy_url(request, target)

    rewritten_lines = []

    for line in text.splitlines():

        stripped = line.strip()

        if not stripped:
            rewritten_lines.append(line)
            continue

        # Rewrite URI attributes:
        # EXT-X-KEY, EXT-X-MAP, EXT-X-MEDIA,
        # EXT-X-I-FRAME-STREAM-INF, etc.
        if stripped.startswith("#"):

            def replace_uri(match):
                original = (
                    match.group(2)
                    if match.group(2) is not None
                    else match.group(3)
                )

                rewritten = rewrite_url(original)

                return match.group(1) + '"' + rewritten + '"'

            line = URI_PATTERN.sub(replace_uri, line)

            rewritten_lines.append(line)
            continue

        # Rewrite ordinary playlist resource lines:
        # nested M3U8 playlists, TS, M4S, AAC, etc.
        leading = line[:len(line) - len(line.lstrip())]
        trailing = line[len(line.rstrip()):]

        resource = stripped

        rewritten_lines.append(
            leading + rewrite_url(resource) + trailing
        )

    return "\n".join(rewritten_lines) + "\n"


# --------------------------------------------------
# HEALTH CHECK
# --------------------------------------------------

@app.get("/")
@app.get("/health")
async def health():
    return {
        "status": "online",
        "service": "HLS Proxy",
        "upstream": UPSTREAM_HOST
    }


# --------------------------------------------------
# HLS PROXY
# --------------------------------------------------

@app.api_route("/proxy", methods=["GET", "HEAD"])
async def proxy(request: Request):

    target = request.query_params.get("url") or UPSTREAM_URL

    target = validate_url(target)

    headers = UPSTREAM_HEADERS.copy()

    # Forward byte-range requests for video seeking.
    for name in ("range", "if-range"):
        value = request.headers.get(name)
        if value:
            headers[name] = value

    client = httpx.AsyncClient(
        timeout=TIMEOUT,
        follow_redirects=False
    )

    try:
        upstream = await open_upstream(
            client,
            request.method,
            target,
            headers
        )

        # Remove hop-by-hop and encoding headers.
        response_headers = {}

        for key in (
            "content-type",
            "cache-control",
            "content-range",
            "accept-ranges",
            "etag",
            "last-modified",
            "expires",
        ):
            if key in upstream.headers:
                response_headers[key] = upstream.headers[key]

        # Determine whether the response is an HLS playlist.
        content_type = upstream.headers.get(
            "content-type", ""
        ).lower()

        is_playlist = (
            urlparse(str(upstream.url)).path.lower().endswith(".m3u8")
            or "mpegurl" in content_type
            or "x-mpegurl" in content_type
        )

        # ------------------------------------------
        # PLAYLIST RESPONSE
        # ------------------------------------------

        if is_playlist:

            body = await upstream.aread()

            await upstream.aclose()
            await client.aclose()

            if upstream.status_code >= 400:
                return Response(
                    content=body,
                    status_code=upstream.status_code,
                    headers=response_headers
                )

            rewritten = rewrite_playlist(
                body,
                str(upstream.url),
                request
            )

            return Response(
                content=rewritten.encode("utf-8"),
                status_code=upstream.status_code,
                media_type="application/vnd.apple.mpegurl",
                headers={
                    "Cache-Control": "no-store"
                }
            )

        # ------------------------------------------
        # VIDEO SEGMENTS / KEYS / OTHER RESOURCES
        # ------------------------------------------

        if request.method == "HEAD":
            await upstream.aclose()
            await client.aclose()

            return Response(
                status_code=upstream.status_code,
                headers=response_headers
            )

        async def stream_response():
            try:
                async for chunk in upstream.aiter_bytes():
                    yield chunk
            finally:
                await upstream.aclose()
                await client.aclose()

        return StreamingResponse(
            stream_response(),
            status_code=upstream.status_code,
            headers=response_headers
        )

    except HTTPException:
        await client.aclose()
        raise

    except httpx.TimeoutException:
        await client.aclose()
        raise HTTPException(504, "Upstream timed out")

    except httpx.RequestError as e:
        await client.aclose()
        raise HTTPException(
            502,
            f"Upstream connection failed: {str(e)}"
        )

    except Exception:
        await client.aclose()
        raise HTTPException(500, "Proxy internal error")
