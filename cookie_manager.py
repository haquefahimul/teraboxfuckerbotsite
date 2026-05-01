"""
Cookie Manager for Terabox API

Credits: mojaalagevau

Reads cookies from cookies.txt in Netscape format.
Supports hot-reloading via the /11223344 bot command.

Netscape format: domain \t include_subdomains \t path \t secure \t expiry \t name \t value
Lines starting with # are comments. Blank lines are ignored.
#HttpOnly_ prefix on domain means the cookie is HTTP-only.
"""

import os
import logging
import threading
from pathlib import Path

logger = logging.getLogger(__name__)

COOKIES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cookies.txt")
_lock = threading.Lock()
_cached_cookies = None


def parse_netscape_cookies(text: str) -> dict:
    """Parse Netscape/Mozilla cookie file text into a dict {name: value}.

    Netscape format per line:
        domain  include_subdomains  path  secure  expiry  name  value
    Fields are separated by tabs.
    Lines starting with # are comments.
    #HttpOnly_ prefix on domain indicates HTTP-only cookies (still parsed).
    """
    cookies = {}
    for line in text.splitlines():
        line = line.strip()
        # Skip empty lines
        if not line:
            continue
        # #HttpOnly_ prefix means HTTP-only cookie (still valid, NOT a comment)
        is_httponly = False
        if line.startswith("#HttpOnly_"):
            is_httponly = True
            # Don't skip - this is a real cookie line
        elif line.startswith("#"):
            # Regular comment line - skip
            continue
        parts = line.split("\t")
        if len(parts) < 7:
            # Try space-separated as fallback
            parts = line.split()
            if len(parts) < 7:
                continue
        domain = parts[0]
        # Strip #HttpOnly_ prefix if present
        if domain.startswith("#HttpOnly_"):
            domain = domain[len("#HttpOnly_"):]
        # Also strip leading dot from domain
        if domain.startswith("."):
            domain = domain[1:]

        name = parts[5].strip()
        value = parts[6].strip()

        if name and value:
            cookies[name] = value

    return cookies


def load_cookies() -> dict:
    """Load cookies from cookies.txt file. Always re-reads from file (no cache)."""
    global _cached_cookies
    with _lock:
        return _reload_cookies_unlocked()


def _reload_cookies_unlocked() -> dict:
    """Internal: reload cookies from file (must hold _lock)."""
    global _cached_cookies
    try:
        cookies_path = Path(COOKIES_FILE)
        if cookies_path.exists():
            text = cookies_path.read_text(encoding="utf-8", errors="ignore")
            _cached_cookies = parse_netscape_cookies(text)
            logger.info(f"Loaded {len(_cached_cookies)} cookies from {COOKIES_FILE}")
        else:
            logger.warning(f"Cookies file not found: {COOKIES_FILE}")
            _cached_cookies = {}
    except Exception as e:
        logger.error(f"Error reading cookies file: {e}")
        _cached_cookies = {}
    return _cached_cookies.copy()


def reload_cookies() -> dict:
    """Force reload cookies from file (e.g. after update)."""
    with _lock:
        return _reload_cookies_unlocked()


def update_cookies_from_text(text: str) -> dict:
    """Parse new cookies from Netscape format text and save to cookies.txt.

    This is called by the /11223344 bot command to hot-swap cookies.
    It APPENDS or OVERWRITES the cookies.txt file and reloads.
    """
    global _cached_cookies
    new_cookies = parse_netscape_cookies(text)

    if not new_cookies:
        logger.warning("No valid cookies found in provided text")
        return load_cookies()

    with _lock:
        # Write the new cookies text to file (replace entire file)
        try:
            with open(COOKIES_FILE, "w", encoding="utf-8") as f:
                f.write(text.rstrip() + "\n")
            logger.info(f"Saved {len(new_cookies)} cookies to {COOKIES_FILE}")
        except Exception as e:
            logger.error(f"Error saving cookies file: {e}")

        # Reload from file to ensure consistency
        _cached_cookies = None  # Clear cache to force reload
        _reload_cookies_unlocked()

    return load_cookies()


def get_cookie_status() -> dict:
    """Return current cookie status info for health check."""
    cookies = load_cookies()
    return {
        "loaded": len(cookies),
        "keys": list(cookies.keys()),
        "file_exists": os.path.exists(COOKIES_FILE),
        "file_path": COOKIES_FILE,
    }
