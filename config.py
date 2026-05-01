"""
Terabox API - Configuration

Credits: mojaalagevau

EDIT THIS FILE to configure everything.
No environment variables needed — just change the values below.
"""

# ---------------------------------------------------------------------------
# Telegram Bot Settings
# ---------------------------------------------------------------------------

# Your Telegram bot token from @BotFather (e.g. "123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11")
# Leave empty ("") to disable the bot — API server will still work fine.
BOT_TOKEN = "8624008885:AAEbINEfz-GdOtAlubz6GAZtPWnT09QJ2FY"

# Base URL of your FastAPI server (e.g. "https://your-app.onrender.com")
# Used by the bot to generate /stream download links that work without client cookies.
# Leave empty if you only use the bot without the API server.
API_BASE_URL = "https://teraboxfuckerbotsite.onrender.com"

# Comma-separated Telegram user IDs allowed to use the bot.
# Leave empty ("") to allow everyone.
# Example: "123456789,987654321"
ALLOWED_USERS = "7384283560,8433326167"

# Secret command prefix to update cookies via Telegram.
# Default: /11223344 <netscape cookies>
SECRET_COMMAND = "11223344"


# ---------------------------------------------------------------------------
# Server Settings
# ---------------------------------------------------------------------------

# Which port the FastAPI server runs on
PORT = 8080

# Whether to start the API server (set to "false" to only run the bot)
RUN_API = "true"

# Whether to start the Telegram bot (set to "true" to also run the bot)
RUN_BOT = "true"
