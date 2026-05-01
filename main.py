"""
Terabox API - FastAPI Server

Credits: mojaalagevau

A self-hosted Terabox link resolver and download proxy.
Resolves Terabox share links into downloadable file info and provides
a cookie-injecting proxy so downloads work on any device without client cookies.

Interactive Docs:
  Swagger UI  -> /docs
  ReDoc       -> /redoc
"""

import re
import time
import logging
import requests as http_requests
from urllib.parse import quote
from typing import List, Optional, Dict, Any
from pydantic import BaseModel, Field
from fastapi import FastAPI, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse

from cookie_manager import load_cookies, get_cookie_status
from terabox_resolver import (
    validate_terabox_url, resolve_terabox_url, SUPPORTED_DOMAINS
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Pydantic Models (for auto-generated docs & response validation)
# ---------------------------------------------------------------------------

class CookieStatus(BaseModel):
    """Status of the server-side cookie store."""
    loaded: int = Field(..., description="Number of cookies currently loaded from cookies.txt")
    keys: List[str] = Field(..., description="Cookie name keys that are loaded")
    file_exists: bool = Field(..., description="Whether the cookies.txt file exists on disk")
    file_path: str = Field(..., description="Absolute path to the cookies.txt file")

    model_config = {
        "json_schema_extra": {
            "examples": [{
                "loaded": 9,
                "keys": ["ndus", "ndut_fmt", "csrfToken", "lang", "browserid", "__stripe_mid", "__stripe_sid", "ndut_fmv", "g_state"],
                "file_exists": True,
                "file_path": "/app/cookies.txt"
            }]
        }
    }


class FileInfo(BaseModel):
    """Information about a single file inside a Terabox share link."""
    file_name: str = Field(..., description="Name of the file on Terabox")
    size: str = Field(..., description="Human-readable file size (e.g. '245.31 MB')")
    size_bytes: int = Field(..., description="File size in bytes")
    download_url: str = Field(..., description="dlink URL from Terabox API (requires cookies to download directly). Use /stream to proxy-download without client cookies.")
    is_directory: bool = Field(..., description="Whether this item is a directory (folders are auto-expanded, so this is always False)")
    modify_time: str = Field(..., description="Last modified timestamp (YYYY-MM-DD HH:MM:SS)")
    share_id: Any = Field(..., description="Terabox share ID (integer or string depending on API response)")
    uk: Any = Field(..., description="Terabox user key (integer or string depending on API response)")
    fs_id: Any = Field("", description="Filesystem ID of the file (integer or string)")
    md5: str = Field("", description="MD5 hash of the file")

    model_config = {
        "json_schema_extra": {
            "examples": [{
                "file_name": "video_recording.webm",
                "size": "245.31 MB",
                "size_bytes": 257179648,
                "download_url": "https://dm-d.1024tera.com/file/abc123?fid=...",
                "is_directory": False,
                "modify_time": "2026-04-25 22:04:04",
                "share_id": 2230199145,
                "uk": 4400725590025,
                "fs_id": 255043506849185,
                "md5": "a1b2c3d4e5f6..."
            }]
        }
    }


class HomeResponse(BaseModel):
    """Root endpoint - service information and usage guide."""
    status: str = Field(..., description="Service status")
    developer: str = Field(..., description="Developer credit")
    usage: str = Field(..., description="How to use the /api endpoint")
    stream_usage: str = Field(..., description="How to use the /stream endpoint")
    supported_domains: List[str] = Field(..., description="List of Terabox domains this API can resolve")
    cookie_status: CookieStatus = Field(..., description="Current cookie store status")

    model_config = {
        "json_schema_extra": {
            "examples": [{
                "status": "API Running",
                "developer": "mojaalagevau",
                "usage": "/api?url=TERABOX_SHARE_URL",
                "stream_usage": "/stream?url=<download_url>&name=<filename>",
                "supported_domains": ["terabox.com", "1024tera.com", "dubox.com", "..."],
                "cookie_status": {"loaded": 9, "keys": ["ndus", "csrfToken"], "file_exists": True, "file_path": "/app/cookies.txt"}
            }]
        }
    }


class HealthResponse(BaseModel):
    """Health check response."""
    status: str = Field(..., description="Health status of the service")
    cookies: CookieStatus = Field(..., description="Cookie store status")

    model_config = {
        "json_schema_extra": {
            "examples": [{
                "status": "healthy",
                "cookies": {"loaded": 9, "keys": ["ndus", "csrfToken"], "file_exists": True, "file_path": "/app/cookies.txt"}
            }]
        }
    }


class ApiSuccessResponse(BaseModel):
    """Successful resolution of a Terabox share link."""
    status: str = Field("success", description="Always 'success'")
    url: str = Field(..., description="The original Terabox share URL that was resolved")
    files: List[FileInfo] = Field(..., description="List of files found in the share link")
    processing_time: str = Field(..., description="Time taken to resolve the link (e.g. '3.45s')")
    file_count: int = Field(..., description="Number of files found")
    cookies: str = Field(..., description="Cookie status at time of request ('valid' or 'missing')")
    note: str = Field(..., description="Helpful note about how to download files")

    model_config = {
        "json_schema_extra": {
            "examples": [{
                "status": "success",
                "url": "https://1024tera.com/s/abc123",
                "files": [{
                    "file_name": "video.webm",
                    "size": "245.31 MB",
                    "size_bytes": 257179648,
                    "download_url": "https://dm-d.1024tera.com/file/abc?fid=...",
                    "is_directory": False,
                    "modify_time": "2026-04-25 22:04:04",
                    "share_id": "123",
                    "uk": "440072559002",
                    "fs_id": "456",
                    "md5": "abc123"
                }],
                "processing_time": "3.45s",
                "file_count": 1,
                "cookies": "valid",
                "note": "Use /stream?url=<download_url>&name=<filename> to download any file (no client cookies needed)"
            }]
        }
    }


class ErrorResponse(BaseModel):
    """Error response for failed requests."""
    status: str = Field("error", description="Always 'error'")
    message: str = Field(..., description="Human-readable error description")
    url: Optional[str] = Field(None, description="The URL that caused the error, if applicable")
    supported_domains: Optional[List[str]] = Field(None, description="Supported domains (only on 400 errors)")

    model_config = {
        "json_schema_extra": {
            "examples": [
                {"status": "error", "message": "Invalid Terabox URL format", "url": "https://example.com/invalid", "supported_domains": ["terabox.com", "1024tera.com"]},
                {"status": "error", "message": "No files found or link is empty", "url": "https://1024tera.com/s/abc123"},
                {"status": "error", "message": "No cookies loaded. Update cookies.txt or use /11223344 command."}
            ]
        }
    }


# ---------------------------------------------------------------------------
# FastAPI App
# ---------------------------------------------------------------------------

app = FastAPI(
    title="Terabox API",
    version="2.2.0",
    description=(
        "# Terabox Link Resolver API\n\n"
        "A self-hosted API that resolves Terabox share links into downloadable file info "
        "and provides a **cookie-injecting proxy** so downloads work on any device "
        "(mobile, desktop, another server) without needing Terabox cookies on the client side.\n\n"
        "## How It Works\n\n"
        "1. **Resolve** a Terabox share URL via `GET /api?url=...` to get file metadata and `download_url`\n"
        "2. **Download** any file via `GET /stream?url=<download_url>&name=<filename>` — the server "
        "injects cookies server-side and streams the file to you\n\n"
        "## Authentication\n\n"
        "No API key needed. Cookies are stored server-side in `cookies.txt` (Netscape format).\n"
        "Update them via the Telegram bot's `/11223344` command or by sending a `.txt` file to the bot.\n\n"
        "## Credits\n\n"
        "**mojaalagevau**\n\n"
        "## Supported Domains\n\n"
        + "\n".join(f"- `{d}`" for d in SUPPORTED_DOMAINS)
    ),
    contact={"name": "mojaalagevau"},
    license_info={"name": "MIT"},
    openapi_tags=[
        {"name": "Info", "description": "Service information and health checks"},
        {"name": "Resolve", "description": "Resolve Terabox share links to file lists with download URLs"},
        {"name": "Download", "description": "Proxy-download files with server-side cookie injection (no client cookies needed)"},
    ],
)

REQUEST_TIMEOUT = 30


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@app.get(
    "/",
    response_model=HomeResponse,
    tags=["Info"],
    summary="Service information",
    description="Returns service status, usage instructions, supported domains, and current cookie store status.",
)
def home():
    """Service info — status, usage, supported domains, cookies."""
    return {
        "status": "API Running",
        "developer": "mojaalagevau",
        "usage": "/api?url=TERABOX_SHARE_URL",
        "stream_usage": "/stream?url=<download_url>&name=<filename>",
        "supported_domains": SUPPORTED_DOMAINS,
        "cookie_status": get_cookie_status(),
    }


@app.get(
    "/health",
    response_model=HealthResponse,
    tags=["Info"],
    summary="Health check",
    description="Quick health check endpoint. Returns service status and cookie store information. Useful for monitoring and uptime checks.",
)
def health():
    """Health check — service status and cookie info."""
    return {
        "status": "healthy",
        "cookies": get_cookie_status(),
    }


@app.get(
    "/api",
    response_model=ApiSuccessResponse,
    responses={
        400: {"model": ErrorResponse, "description": "Invalid Terabox URL format"},
        404: {"model": ErrorResponse, "description": "No files found in the share link"},
        500: {"model": ErrorResponse, "description": "Server error (cookies missing, upstream failure, etc.)"},
    },
    tags=["Resolve"],
    summary="Resolve a Terabox share link",
    description=(
        "Resolves a Terabox share URL and returns a list of files with their metadata "
        "and `download_url`.\n\n"
        "The `download_url` is a dlink from Terabox's API that **requires cookies** to download "
        "directly. To download without cookies on the client side, use the `/stream` endpoint "
        "with the `download_url` as the `url` parameter.\n\n"
        "**Example flow:**\n"
        "1. `GET /api?url=https://1024tera.com/s/abc123`\n"
        "2. From the response, take `files[0].download_url`\n"
        "3. `GET /stream?url=<that_download_url>&name=<filename>` to download"
    ),
)
def api_handler(
    url: str = Query(
        ...,
        description="Full Terabox share URL to resolve",
        examples=[
            "https://1024tera.com/s/11VWkHKWpTwTkCARnb0MY-A",
            "https://terabox.com/s/1AbCdEfGhIjKlMnOpQrStU",
            "https://www.1024tera.com/s/SomeShareLink123",
        ],
    )
):
    """Resolve a Terabox share URL to file list with download links."""
    start = time.time()

    if not validate_terabox_url(url):
        return JSONResponse(status_code=400, content={
            "status": "error",
            "message": "Invalid Terabox URL format",
            "supported_domains": SUPPORTED_DOMAINS,
            "url": url,
        })

    try:
        files = resolve_terabox_url(url)
        if not files:
            return JSONResponse(status_code=404, content={
                "status": "error",
                "message": "No files found or link is empty",
                "url": url,
            })

        return {
            "status": "success",
            "url": url,
            "files": files,
            "processing_time": f"{time.time() - start:.2f}s",
            "file_count": len(files),
            "cookies": "valid",
            "note": "Use /stream?url=<download_url>&name=<filename> to download any file (no client cookies needed)",
        }
    except Exception as e:
        logger.error(f"API error: {e}")
        return JSONResponse(status_code=500, content={
            "status": "error",
            "message": str(e),
            "url": url,
        })


@app.get(
    "/stream",
    tags=["Download"],
    summary="Proxy-download a file (cookie-free for clients)",
    description=(
        "Downloads a file from Terabox using server-side cookies and streams it "
        "to the client. This makes downloads **self-sufficient** — the client does "
        "not need any Terabox cookies.\n\n"
        "### Usage\n\n"
        "1. First call `/api?url=<share_url>` to get the `download_url` for each file\n"
        "2. Then call `/stream?url=<download_url>&name=<filename>` to download the file\n\n"
        "### How It Works\n\n"
        "- The server reads cookies from `cookies.txt` (Netscape format)\n"
        "- It makes the request to Terabox with those cookies server-side\n"
        "- It streams the response body directly to you with proper `Content-Disposition` and `Content-Type` headers\n"
        "- Supports Unicode filenames via RFC 5987 (`filename*=UTF-8''...`)\n\n"
        "### Response\n\n"
        "- **200**: File stream with `Content-Type: application/octet-stream` and `Content-Disposition: attachment`\n"
        "- **500**: Error (no cookies, upstream failure, etc.)"
    ),
    responses={
        200: {
            "description": "File stream — binary content streamed directly from Terabox CDN",
            "content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}},
        },
        500: {"model": ErrorResponse, "description": "Server error (no cookies, upstream failure)"},
    },
)
def stream_handler(
    url: str = Query(
        ...,
        description="Download URL (dlink) from the /api response. This is the `download_url` field.",
        examples=[
            "https://dm-d.1024tera.com/file/abc123?fid=440072559002-250528-xxx&mid=yyy",
        ],
    ),
    name: str = Query(
        "",
        description="Filename for the Content-Disposition header. If omitted, extracted from upstream response.",
        examples=["video_recording.webm", "document.pdf"],
    ),
):
    """Proxy-download a file using server-side cookies (no client cookies needed)."""
    cookies = load_cookies()
    if not cookies:
        return JSONResponse(status_code=500, content={
            "status": "error",
            "message": "No cookies available on server. Update cookies.txt or use the /11223344 bot command.",
        })

    try:
        logger.info(f"Streaming: {url[:80]}...")
        resp = http_requests.get(
            url,
            headers={
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:135.0) Gecko/20100101 Firefox/135.0',
                'Accept': '*/*',
                'Connection': 'keep-alive',
            },
            cookies=cookies,
            allow_redirects=True,
            stream=True,
            timeout=REQUEST_TIMEOUT,
        )

        if resp.status_code != 200:
            resp.close()
            return JSONResponse(status_code=resp.status_code, content={
                "status": "error",
                "message": f"Upstream returned {resp.status_code}",
            })

        # Extract filename if not provided
        if not name:
            cd = resp.headers.get('Content-Disposition', '')
            match = re.search(r'filename="?([^"\s]+)"?', cd)
            if match:
                name = match.group(1)
            else:
                name = 'download'

        # Build headers
        content_type = resp.headers.get('Content-Type', 'application/octet-stream')
        content_length = resp.headers.get('Content-Length', '')

        # RFC 5987 for Unicode filenames
        try:
            name.encode('ascii').decode('ascii')
            disposition = f'attachment; filename="{name}"'
        except UnicodeEncodeError:
            disposition = f"attachment; filename*=UTF-8''{quote(name)}"

        headers = {
            'Content-Type': content_type,
            'Content-Disposition': disposition,
        }
        if content_length:
            headers['Content-Length'] = content_length

        def generate():
            try:
                for chunk in resp.iter_content(chunk_size=8192):
                    if chunk:
                        yield chunk
            finally:
                resp.close()

        return StreamingResponse(generate(), headers=headers)

    except Exception as e:
        logger.error(f"Stream error: {e}")
        return JSONResponse(status_code=500, content={
            "status": "error",
            "message": str(e),
        })
