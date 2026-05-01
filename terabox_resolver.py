"""
Terabox Link Resolver - Core Engine

Resolves Terabox share links to download URLs.
Shared by FastAPI server and Telegram bot.

Credits: mojaalagevau

Key fixes over the original code:
- Uses POST method for /share/list (GET returns "need verify" code 460020)
- Merges session cookies from redirects
- Auto-expands folders to list contained files
"""

import re
import json
import time
import logging
import requests
from urllib.parse import urlparse, parse_qs

from cookie_manager import load_cookies

logger = logging.getLogger(__name__)

# Configuration
REQUEST_TIMEOUT = 30
MAX_RETRIES = 3
RETRY_DELAY = 2

# Supported domains
SUPPORTED_DOMAINS = [
    "terabox.com", "1024terabox.com", "teraboxapp.com",
    "teraboxlink.com", "terasharelink.com", "terafileshare.com",
    "www.1024tera.com", "1024tera.com", "1024tera.cn",
    "teraboxdrive.com", "dubox.com"
]

# URL validation regex
TERABOX_URL_REGEX = (
    r'^https:\/\/(www\.)?'
    r'(terabox\.com|1024terabox\.com|teraboxapp\.com|teraboxlink\.com|'
    r'terasharelink\.com|terafileshare\.com|1024tera\.com|1024tera\.cn|'
    r'teraboxdrive\.com|dubox\.com)'
    r'\/(s|sharing\/link)\/[A-Za-z0-9_\-]+'
)

# Page request headers
PAGE_HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:135.0) Gecko/20100101 Firefox/135.0',
    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
    'Accept-Language': 'en-US,en;q=0.5',
    'Connection': 'keep-alive',
    'Upgrade-Insecure-Requests': '1',
    'Sec-Fetch-Dest': 'document',
    'Sec-Fetch-Mode': 'navigate',
    'Sec-Fetch-Site': 'none',
    'Sec-Fetch-User': '?1',
    'Priority': 'u=0, i',
}

# API request headers (POST method required)
API_HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:135.0) Gecko/20100101 Firefox/135.0',
    'Accept': 'application/json, text/plain, */*',
    'Accept-Language': 'en-US,en;q=0.5',
    'Connection': 'keep-alive',
    'Sec-Fetch-Dest': 'empty',
    'Sec-Fetch-Mode': 'cors',
    'Sec-Fetch-Site': 'same-origin',
    'Content-Type': 'application/x-www-form-urlencoded',
}


def validate_terabox_url(url: str) -> bool:
    """Check if URL matches a valid Terabox share link pattern."""
    try:
        return re.match(TERABOX_URL_REGEX, url) is not None
    except Exception:
        return False


def extract_js_token(html: str) -> str:
    """Extract jsToken from page HTML using multiple patterns."""
    patterns = [
        r'fn%28%22(.*?)%22%29',                          # URL-encoded fn("token")
        r'fn\(["\'](.*?)["\']\)',                         # Direct fn('token')
        r'window\.jsToken\s*=\s*["\']([^"\']+)["\']',    # window.jsToken = 'token'
        r'jsToken["\']?\s*(?::|=)\s*["\']([^"\']+)["\']', # jsToken: 'token'
    ]
    for pattern in patterns:
        match = re.search(pattern, html)
        if match:
            return match.group(1)
    raise Exception("Could not extract jsToken from page HTML")


def extract_log_id(html: str) -> str:
    """Extract log_id from HTML, fallback to timestamp."""
    patterns = [
        r'dp-logid=([^&\'"]+)',
        r'log_id["\']?\s*(?::|=)\s*["\']([^"\']+)["\']',
    ]
    for pattern in patterns:
        match = re.search(pattern, html)
        if match:
            return match.group(1)
    return str(int(time.time() * 1000))


def extract_template_data(html: str) -> dict:
    """Extract templateData JSON from page HTML."""
    try:
        match = re.search(r'var templateData\s*=\s*({.*?});', html, re.DOTALL)
        if match:
            return json.loads(match.group(1))
    except Exception as e:
        logger.error(f"templateData extraction error: {e}")
    return {}


def get_surl(response_url: str, original_url: str) -> str:
    """Extract surl parameter from URL."""
    # From redirect URL query params
    parsed = urlparse(response_url)
    qs = parse_qs(parsed.query)
    if 'surl' in qs:
        return qs['surl'][0]

    # From original URL path
    parsed_orig = urlparse(original_url)
    if '/s/' in parsed_orig.path:
        return parsed_orig.path.split('/s/')[1].split('/')[0]

    # From path parts
    parts = parsed_orig.path.strip('/').split('/')
    if 's' in parts:
        idx = parts.index('s')
        if len(parts) > idx + 1:
            return parts[idx + 1]

    # Regex fallback
    for url in [response_url, original_url]:
        match = re.search(r'/(s|sharing/link)/([A-Za-z0-9_\-]+)', url)
        if match:
            return match.group(2)

    raise Exception("Could not extract surl from URL")


def get_api_base(response_url: str) -> str:
    """Determine API base URL from the redirect domain."""
    host = urlparse(response_url).hostname
    return f"https://{host}" if host else "https://www.1024tera.com"


def format_size(size_bytes) -> str:
    """Format size in human-readable format."""
    if not size_bytes:
        return "Unknown"
    try:
        size_bytes = int(size_bytes)
        if size_bytes >= 1024 ** 3:
            return f"{size_bytes / (1024 ** 3):.2f} GB"
        elif size_bytes >= 1024 ** 2:
            return f"{size_bytes / (1024 ** 2):.2f} MB"
        elif size_bytes >= 1024:
            return f"{size_bytes / 1024:.2f} KB"
        else:
            return f"{size_bytes} bytes"
    except Exception:
        return "Unknown"


def make_request(session, url, method='GET', headers=None, data=None,
                 params=None, allow_redirects=True, cookies=None):
    """HTTP request with retry logic."""
    retries = 0
    last_exc = None

    while retries < MAX_RETRIES:
        try:
            resp = session.request(
                method, url,
                headers=headers or PAGE_HEADERS,
                data=data, params=params,
                cookies=cookies,
                allow_redirects=allow_redirects,
                timeout=REQUEST_TIMEOUT,
            )
            if resp.status_code in [403, 429, 503]:
                logger.warning(f"Rate limited ({resp.status_code}), retrying...")
                time.sleep(RETRY_DELAY * (2 ** retries))
                retries += 1
                continue
            resp.raise_for_status()
            return resp
        except (requests.ConnectionError, requests.Timeout) as e:
            logger.warning(f"Connection error: {e}")
            time.sleep(RETRY_DELAY * (2 ** retries))
            retries += 1
            last_exc = e
        except requests.RequestException as e:
            logger.error(f"Request failed: {e}")
            if retries == MAX_RETRIES - 1:
                raise
            time.sleep(RETRY_DELAY)
            retries += 1
            last_exc = e

    raise Exception(f"Max retries exceeded. Last error: {last_exc}")


def resolve_terabox_url(url: str) -> list:
    """Resolve a Terabox share URL and return list of file info dicts.

    Each dict contains:
        file_name, size, size_bytes, download_url,
        is_directory, modify_time, share_id, uk, fs_id, md5

    The download_url is the dlink from Terabox API. Use /stream endpoint
    to proxy-download files with server-side cookies (no client cookies needed).
    """
    cookies = load_cookies()
    if not cookies:
        raise Exception("No cookies loaded. Update cookies.txt or use /11223344 command.")

    session = requests.Session()

    # Step 1: Fetch share page
    logger.info(f"Fetching page: {url}")
    resp = make_request(session, url, headers=PAGE_HEADERS, cookies=cookies)
    html = resp.text
    logger.info(f"Page OK: status={resp.status_code}, len={len(html)}, final_url={resp.url}")

    # Merge session cookies from redirects
    merged = dict(cookies)
    for c in session.cookies:
        merged[c.name] = c.value

    # Step 2: Extract tokens
    js_token = extract_js_token(html)
    log_id = extract_log_id(html)

    # Step 3: Extract template data
    template = extract_template_data(html)

    # Step 4: Get surl
    surl = get_surl(resp.url, url)

    # Step 5: API base URL
    api_base = get_api_base(resp.url)

    # Step 6: Prepare API params
    api_hdr = {**API_HEADERS, 'Referer': resp.url}
    params = {
        'app_id': '250528', 'web': '1', 'channel': 'dubox',
        'clienttype': '0', 'jsToken': js_token, 'dp-logid': log_id,
        'page': '1', 'num': '20', 'order': 'time', 'desc': '1',
        'site_referer': resp.url, 'shorturl': surl, 'root': '1',
    }

    # Step 7: POST /share/list (GET returns "need verify" code 460020)
    logger.info(f"POST {api_base}/share/list")
    resp2 = make_request(session, f'{api_base}/share/list', method='POST',
                         headers=api_hdr, data=params, cookies=merged)
    data2 = resp2.json()

    # Check errors
    err = data2.get('code') or data2.get('errno')
    if err and err != 0:
        msg = data2.get('errmsg', data2.get('err_msg', 'Unknown'))
        raise Exception(f"API error {err}: {msg}")

    if 'list' not in data2 or not data2['list']:
        raise Exception("No files found in shared link")

    file_list = data2['list']
    share_id = data2.get('share_id', '')
    uk = data2.get('uk', '')
    logger.info(f"Found {len(file_list)} items")

    # Step 8: Auto-expand directories
    if any(f.get('isdir') == "1" for f in file_list):
        expanded = []
        for item in file_list:
            if item.get('isdir') == "1":
                logger.info(f"Expanding folder: {item['path']}")
                fp = {
                    'app_id': '250528', 'web': '1', 'channel': 'dubox',
                    'clienttype': '0', 'jsToken': js_token, 'dp-logid': log_id,
                    'page': '1', 'num': '100', 'order': 'asc', 'by': 'name',
                    'site_referer': resp.url, 'shorturl': surl, 'dir': item['path'],
                }
                fr = make_request(session, f'{api_base}/share/list', method='POST',
                                  headers=api_hdr, data=fp, cookies=merged)
                fd = fr.json()
                if 'list' in fd and fd['list']:
                    for sub in fd['list']:
                        if sub.get('isdir') != "1":
                            expanded.append(sub)
            else:
                expanded.append(item)
        file_list = expanded
        logger.info(f"Total files after expansion: {len(file_list)}")

    # Step 9: Build results with download URLs
    results = []
    for fi in file_list:
        dlink = fi.get('dlink', '')
        if not dlink:
            continue

        mt = fi.get('server_mtime', 0)
        try:
            mt_str = time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(int(mt))) if mt else ""
        except Exception:
            mt_str = str(mt)

        results.append({
            "file_name": fi.get("server_filename", "Unknown"),
            "size": format_size(fi.get('size', 0)),
            "size_bytes": int(fi.get('size', 0)) if fi.get('size') else 0,
            "download_url": dlink,
            "is_directory": fi.get("isdir", "0") == "1",
            "modify_time": mt_str,
            "share_id": share_id,
            "uk": uk,
            "fs_id": fi.get("fs_id", ""),
            "md5": fi.get("md5", ""),
        })

    return results
