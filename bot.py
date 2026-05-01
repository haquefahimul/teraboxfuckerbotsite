"""
Terabox Telegram Bot

Separate service that can run independently from the API server.

Credits: mojaalagevau

Features:
  - Send any Terabox link -> Bot replies with download links
  - Send a .txt file with Netscape cookies -> Bot auto-detects, parses, and updates cookies
  - /11223344 <netscape cookies> -> Secret command to update cookies via text
  - /start -> Welcome message
  - /status -> Cookie & service status

All settings are in config.py — edit that file, not this one.
"""

import re
import logging
import asyncio
from typing import Optional

try:
    from telegram import Update
    from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes
except ImportError:
    print("ERROR: python-telegram-bot not installed. Run: pip install python-telegram-bot")
    raise

from config import BOT_TOKEN, API_BASE_URL, ALLOWED_USERS, SECRET_COMMAND
from cookie_manager import load_cookies, update_cookies_from_text, get_cookie_status, reload_cookies
from terabox_resolver import validate_terabox_url, resolve_terabox_url, SUPPORTED_DOMAINS

logger = logging.getLogger(__name__)


def is_allowed_user(user_id: int) -> bool:
    """Check if user is in the allowed list (if configured)."""
    if not ALLOWED_USERS:
        return True  # No restriction
    allowed = [uid.strip() for uid in ALLOWED_USERS.split(",") if uid.strip()]
    return str(user_id) in allowed


def looks_like_netscape_cookies(text: str) -> bool:
    """Heuristic check: does this text look like Netscape cookie data?

    We look for tab-separated lines with 7+ fields where the fields
    match cookie structure (domain, include_subdomains, path, secure, expiry, name, value),
    or #HttpOnly_ prefixed lines. We validate that key fields actually look like cookie data:
    - Field 2 (include_subdomains) should be TRUE/FALSE
    - Field 3 (path) should start with /
    - Field 4 (secure) should be TRUE/FALSE
    """
    lines = text.strip().splitlines()
    if not lines:
        return False

    cookie_line_count = 0
    for line in lines:
        line = line.strip()
        if not line:
            continue
        if line.startswith("#HttpOnly_"):
            cookie_line_count += 1
            continue
        if line.startswith("#"):
            continue
        # Tab-separated with 7+ fields = cookie line
        parts = line.split("\t")
        if len(parts) >= 7:
            # Validate structure: fields 1-3 should look like cookie fields
            inc_sub = parts[1].strip().upper()
            path = parts[2].strip()
            secure = parts[3].strip().upper()
            if inc_sub in ("TRUE", "FALSE") and path.startswith("/") and secure in ("TRUE", "FALSE"):
                cookie_line_count += 1
            continue
        # Do NOT fall back to space-separated — too many false positives
        # Real cookie files use tabs

    # If at least 1 valid cookie line found, it's likely cookie data
    return cookie_line_count > 0


async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /start command."""
    user = update.effective_user
    if not is_allowed_user(user.id):
        await update.message.reply_text("You are not authorized to use this bot.")
        return

    await update.message.reply_text(
        f"Hey {user.first_name}!\n\n"
        f"Send me any Terabox link and I'll give you download links.\n\n"
        f"You can also send a .txt file with Netscape cookies and I'll auto-detect and update them for both the bot and the API server.\n\n"
        f"Supported domains:\n"
        + "\n".join(f"  - {d}" for d in SUPPORTED_DOMAINS[:6])
        + f"\n  - ...and {len(SUPPORTED_DOMAINS) - 6} more\n\n"
        f"Commands:\n"
        f"  /status - Check cookie status\n"
        f"  /start  - Show this message\n"
        f"  /{SECRET_COMMAND} <cookies> - Update cookies via text"
    )


async def status_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /status command."""
    user = update.effective_user
    if not is_allowed_user(user.id):
        return

    status = get_cookie_status()
    cookie_keys = status.get('keys', [])
    await update.message.reply_text(
        f"Service Status\n\n"
        f"Cookies loaded: {status.get('loaded', 0)}\n"
        f"Cookie keys: {', '.join(cookie_keys[:6])}{'...' if len(cookie_keys) > 6 else ''}\n"
        f"File exists: {'Yes' if status.get('file_exists') else 'No'}\n"
        f"Bot: Running",
    )


async def secret_cookie_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /11223344 <cookies> secret command to update cookies.

    Usage: /11223344 <full netscape cookie text>
    The bot parses the cookies, saves them to cookies.txt, and reloads.
    Since bot and API share the same cookies.txt, both services get the update.
    """
    user = update.effective_user
    if not is_allowed_user(user.id):
        return

    # Get the full message text after the command
    message_text = update.message.text or ""
    # Remove the command prefix
    cookie_text = message_text.split(None, 1)
    if len(cookie_text) < 2:
        await update.message.reply_text(
            f"No cookies provided.\n\n"
            f"Usage: /{SECRET_COMMAND} <netscape cookies>\n\n"
            "Paste the full Netscape cookie text after the command.\n\n"
            "Alternatively, just send a .txt file with cookies and I'll auto-detect it.",
        )
        return

    raw_cookies = cookie_text[1].strip()
    await update.message.reply_text("Updating cookies...")

    try:
        new_cookies = update_cookies_from_text(raw_cookies)
        count = len(new_cookies)
        if count > 0:
            await update.message.reply_text(
                f"Cookies updated successfully!\n\n"
                f"Loaded: {count} cookies\n"
                f"Keys: {', '.join(list(new_cookies.keys())[:6])}{'...' if count > 6 else ''}\n\n"
                f"Cookies saved to cookies.txt. Both bot and API server will use the new cookies.",
            )
        else:
            await update.message.reply_text(
                "Cookie text was parsed but no valid cookies found.\n"
                "Make sure you paste in Netscape format (tab-separated).\n\n"
                "Tip: You can also just send a .txt file with cookies."
            )
    except Exception as e:
        await update.message.reply_text(f"Error updating cookies: {e}")


async def handle_document(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle incoming documents (.txt files) — auto-detect Netscape cookies.

    When a user sends a .txt file, the bot:
    1. Downloads the file
    2. Reads its content
    3. Checks if it looks like Netscape cookie data
    4. If yes, parses and updates cookies.txt (shared by bot AND API server)
    5. Confirms the update

    This is the easiest way to update cookies — just export from your browser
    using Cookie-Editor extension and send the .txt file directly to the bot.
    """
    user = update.effective_user
    if not is_allowed_user(user.id):
        return

    doc = update.message.document
    if not doc:
        return

    file_name = doc.file_name or ""
    # Only process .txt files
    if not file_name.lower().endswith(".txt"):
        return

    await update.message.reply_text(f"Received file: {file_name}\nChecking for cookies...")

    try:
        # Download the file from Telegram
        tg_file = await context.bot.get_file(doc.file_id)
        # Read file content (Telegram files are small for cookies, safe to read all)
        import io
        content_bytes = io.BytesIO()
        await tg_file.download_to_memory(content_bytes)
        content_bytes.seek(0)
        file_text = content_bytes.read().decode("utf-8", errors="ignore")

        # Check if it looks like Netscape cookies
        if not looks_like_netscape_cookies(file_text):
            await update.message.reply_text(
                "This .txt file doesn't appear to contain Netscape cookie data.\n\n"
                "Expected format: tab-separated lines with 7 fields each:\n"
                "domain\\tinclude_subdomains\\tpath\\tsecure\\texpiry\\tname\\tvalue\n\n"
                "Tip: Use the Cookie-Editor browser extension to export cookies in Netscape format."
            )
            return

        # Parse and update cookies (shared cookies.txt for bot + API)
        new_cookies = update_cookies_from_text(file_text)
        count = len(new_cookies)

        if count > 0:
            await update.message.reply_text(
                f"Cookies updated from file!\n\n"
                f"File: {file_name}\n"
                f"Loaded: {count} cookies\n"
                f"Keys: {', '.join(list(new_cookies.keys())[:6])}{'...' if count > 6 else ''}\n\n"
                f"Cookies saved to cookies.txt. Both bot and API server will use the new cookies immediately.",
            )
        else:
            await update.message.reply_text(
                "File looked like cookie data but no valid cookies could be parsed.\n"
                "Make sure it's in Netscape format (tab-separated)."
            )

    except Exception as e:
        logger.error(f"Error processing document: {e}")
        await update.message.reply_text(f"Error processing file: {e}")


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle incoming text messages — extract Terabox links and resolve them."""
    user = update.effective_user
    if not is_allowed_user(user.id):
        return

    text = update.message.text or ""

    # Find Terabox URLs in the message
    full_urls = re.findall(r'https?://[^\s<>"\']+', text)
    terabox_urls = [u for u in full_urls if validate_terabox_url(u)]

    if not terabox_urls:
        return  # Not a Terabox link, ignore

    for turl in terabox_urls:
        await update.message.reply_text("Resolving link...")

        try:
            files = resolve_terabox_url(turl)

            if not files:
                await update.message.reply_text("No files found in this link.")
                continue

            # Build response message
            lines = [f"{len(files)} file(s) found:\n"]

            for i, f in enumerate(files, 1):
                lines.append(f"{i}. {f['file_name']}")
                lines.append(f"   Size: {f['size']}")

                # Download link (dlink) - works via /stream proxy or directly
                download_url = f['download_url']

                # If API server is running, construct /stream URL for cookie-free download
                if API_BASE_URL:
                    from urllib.parse import quote as url_quote
                    stream_url = f"{API_BASE_URL}/stream?url={url_quote(download_url, safe='')}&name={url_quote(f['file_name'], safe='')}"
                    lines.append(f"   Download: {stream_url}")
                else:
                    lines.append(f"   Download: {download_url}")

                lines.append("")

            # Split into multiple messages if too long (Telegram limit ~4096)
            msg = "\n".join(lines)
            if len(msg) > 4000:
                # Send per-file
                for i, f in enumerate(files, 1):
                    download_url = f['download_url']
                    if API_BASE_URL:
                        from urllib.parse import quote as url_quote
                        stream_url = f"{API_BASE_URL}/stream?url={url_quote(download_url, safe='')}&name={url_quote(f['file_name'], safe='')}"
                        fmsg = (
                            f"{i}. {f['file_name']}\n"
                            f"Size: {f['size']}\n"
                            f"Download: {stream_url}"
                        )
                    else:
                        fmsg = (
                            f"{i}. {f['file_name']}\n"
                            f"Size: {f['size']}\n"
                            f"Download: {download_url}"
                        )
                    await update.message.reply_text(fmsg)
            else:
                await update.message.reply_text(msg)

        except Exception as e:
            logger.error(f"Bot resolve error: {e}")
            await update.message.reply_text(f"Error: {e}")


def run_bot():
    """Start the Telegram bot."""
    if not BOT_TOKEN:
        logger.error("BOT_TOKEN not set! Edit config.py and add your bot token.")
        print("ERROR: BOT_TOKEN not set! Edit config.py and add your bot token.")
        return

    logger.info(f"Starting Telegram bot... (secret command: /{SECRET_COMMAND})")

    app = Application.builder().token(BOT_TOKEN).build()

    # Register handlers
    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("status", status_cmd))
    app.add_handler(CommandHandler(SECRET_COMMAND, secret_cookie_cmd))
    # Document handler: .txt files for cookie updates
    app.add_handler(MessageHandler(filters.Document.FileExtension("txt"), handle_document))
    # Text handler: Terabox links
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))

    # Start polling
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    run_bot()
