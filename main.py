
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

ALLOWED_ORIGINS = [
    "https://netout.pages.dev",
    "https://vidout.pages.dev",
]

UPSTREAM_HOST = "gzip.rousav.tech"

ALLOWED_HOSTS = {
    host.strip().lower()
    for host in os.getenv(
        "UPSTREAM_ALLOWED_HOSTS",
        UPSTREAM_HOST
    ).split(",")
    if host.strip()
}

TIMEOUT = httpx.Timeout(
    30.0,
    read=60.0,
    connect=15.0
)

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

# --------------------------------------------------
# UPSTREAM HEADERS
# --------------------------------------------------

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

# --------------------------------------------------
# URL VALIDATION
# --------------------------------------------------

def validate_url(url):

    try:
        parsed = urlparse(url)
    except Exception:
        raise HTTPException(400, "Invalid URL")

    if parsed.scheme not in ("http", "https"):
        raise HTTPException(403, "Invalid URL scheme")

    if not parsed.hostname:
        raise HTTPException(400, "Missing hostname")

    hostname = parsed.hostname.lower()

    if hostname not in ALLOWED_HOSTS:
        raise HTTPException(
            403,
            f"Upstream host not allowed: {hostname}"
        )

    if parsed.port and parsed.port not in (80, 443):
        raise HTTPException(403, "Invalid port")

    if parsed.username or parsed.password:
        raise HTTPException(403, "URL credentials not allowed")

    return url


# --------------------------------------------------
# UPSTREAM REQUEST WITH REDIRECT SUPPORT
# --------------------------------------------------

async def open_upstream(client, method, url, headers):

    url = validate_url(url)

    for _ in range(6):

        upstream = await client.send(
            client.build_request(
                method,
                url,
                headers=headers
            ),
            stream=True
        )

        if upstream.status_code not in (
            301, 302, 303, 307, 308
        ):
            return upstream

        location = upstream.headers.get("location")

        await upstream.aclose()

        if not location:
            raise HTTPException(
                502,
                "Upstream redirect without location"
            )

        url = validate_url(urljoin(url, location))

    raise HTTPException(502, "Too many redirects")


# --------------------------------------------------
# BUILD PROXY URL
# --------------------------------------------------

def make_proxy_url(request, target):

    return (
        str(request.base_url).rstrip("/")
        + "/proxy?url="
        + quote(target, safe="")
    )


# --------------------------------------------------
# HLS PLAYLIST REWRITER
# --------------------------------------------------

URI_PATTERN = re.compile(
    r'(\bURI\s*=\s*)(?:"([^"]*)"|([^,\s]*))',
    re.IGNORECASE
)


def rewrite_playlist(content, base_url, request):

    text = content.decode("utf-8-sig")

    def rewrite_url(original):

        original = original.strip()

        if not original:
            return original

        # Preserve non-HTTP resource schemes.
        if original.lower().startswith((
            "data:",
            "skd:",
            "urn:"
        )):
            return original

        absolute = urljoin(base_url, original)

        parsed = urlparse(absolute)

        if parsed.scheme not in ("http", "https"):
            return original

        validate_url(absolute)

        return make_proxy_url(request, absolute)

    output = []

    for line in text.splitlines():

        stripped = line.strip()

        if not stripped:
            output.append(line)
            continue

        # HLS tags containing URI attributes.
        if stripped.startswith("#"):

            def replace_uri(match):

                original = (
                    match.group(2)
                    if match.group(2) is not None
                    else match.group(3)
                )

                rewritten = rewrite_url(original)

                return (
                    match.group(1)
                    + '"'
                    + rewritten
                    + '"'
                )

            output.append(
                URI_PATTERN.sub(replace_uri, line)
            )

        else:
            # Nested playlists, media segments and other
            # ordinary URI lines.
            leading = line[:len(line) - len(line.lstrip())]
            trailing = line[len(line.rstrip()):]

            output.append(
                leading
                + rewrite_url(stripped)
                + trailing
            )

    return "\n".join(output) + "\n"


# --------------------------------------------------
# HEALTH CHECK
# --------------------------------------------------

@app.get("/")
@app.get("/health")
async def health():

    return {
        "status": "online",
        "service": "HLS Proxy",
        "upstream": "query parameter required",
        "default_upstream": None
    }


# --------------------------------------------------
# MAIN PROXY
# --------------------------------------------------

@app.api_route("/proxy", methods=["GET", "HEAD"])
async def proxy(request: Request):

    # No default upstream URL.
    target = request.query_params.get("url")

    if not target:
        raise HTTPException(
            status_code=400,
            detail="Missing required url parameter"
        )

    target = validate_url(target)

    headers = UPSTREAM_HEADERS.copy()

    # Forward byte-range requests for seeking.
    for name in ("range", "if-range"):

        value = request.headers.get(name)

        if value:
            headers[name] = value

    # Avoid compressed range responses.
    if "range" in headers:
        headers["Accept-Encoding"] = "identity"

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

        upstream_url = str(upstream.url)

        content_type = upstream.headers.get(
            "content-type", ""
        ).lower()

        # Detect HLS playlists.
        is_playlist = (
            urlparse(upstream_url).path.lower().endswith(".m3u8")
            or "mpegurl" in content_type
            or "x-mpegurl" in content_type
        )

        # Forward relevant response headers.
        response_headers = {}

        for key in (
            "content-type",
            "content-range",
            "accept-ranges",
            "etag",
            "last-modified",
            "cache-control",
            "expires",
            "content-disposition",
        ):

            if key in upstream.headers:
                response_headers[key] = upstream.headers[key]

        # ------------------------------------------
        # HLS PLAYLIST
        # ------------------------------------------

        if is_playlist and request.method == "GET":

            body = await upstream.aread()

            status_code = upstream.status_code

            await upstream.aclose()
            await client.aclose()

            if status_code >= 400:

                return Response(
                    content=body,
                    status_code=status_code,
                    headers=response_headers
                )

            rewritten = rewrite_playlist(
                body,
                upstream_url,
                request
            )

            return Response(
                content=rewritten.encode("utf-8"),
                status_code=status_code,
                media_type="application/vnd.apple.mpegurl",
                headers={
                    "Cache-Control": "no-store"
                }
            )

        # ------------------------------------------
        # HEAD REQUEST
        # ------------------------------------------

        if request.method == "HEAD":

            status_code = upstream.status_code

            await upstream.aclose()
            await client.aclose()

            return Response(
                status_code=status_code,
                headers=response_headers
            )

        # ------------------------------------------
        # VIDEO SEGMENTS / KEYS / OTHER RESOURCES
        # ------------------------------------------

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

        raise HTTPException(
            504,
            "Upstream request timed out"
        )

    except httpx.RequestError as e:

        await client.aclose()

        raise HTTPException(
            502,
            f"Upstream connection failed: {str(e)}"
        )

    except Exception:

        await client.aclose()

        raise HTTPException(
            500,
            "Proxy internal error"
        )
