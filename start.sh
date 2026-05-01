#!/bin/bash
# Terabox API - Startup Script
# All settings come from config.py — edit that file to configure.
#
# You can still override with env vars if you want:
#   RUN_API=true RUN_BOT=true PORT=3000 bash start.sh

set -e

# Read from config.py, allow env var overrides
RUN_API="${RUN_API:-$(python3 -c 'from config import RUN_API; print(RUN_API)' 2>/dev/null || echo 'true')}"
RUN_BOT="${RUN_BOT:-$(python3 -c 'from config import RUN_BOT; print(RUN_BOT)' 2>/dev/null || echo 'false')}"
PORT="${PORT:-$(python3 -c 'from config import PORT; print(PORT)' 2>/dev/null || echo '3000')}"

echo "=========================================="
echo " Terabox API - Starting Services"
echo "=========================================="
echo " RUN_API:       $RUN_API"
echo " RUN_BOT:       $RUN_BOT"
echo " PORT:          $PORT"
echo "=========================================="

# Start API server in background if enabled
if [ "$RUN_API" = "true" ]; then
    echo "Starting FastAPI server on port $PORT..."
    uvicorn main:app --host 0.0.0.0 --port $PORT &
    API_PID=$!
    echo "   API PID: $API_PID"
fi

# Start Telegram bot in background if enabled
if [ "$RUN_BOT" = "true" ]; then
    BOT_TOKEN_CHECK=$(python3 -c 'from config import BOT_TOKEN; print("set" if BOT_TOKEN else "missing")' 2>/dev/null || echo "missing")
    if [ "$BOT_TOKEN_CHECK" = "missing" ]; then
        echo "BOT_TOKEN not set in config.py! Bot cannot start."
    else
        echo "Starting Telegram bot..."
        python3 bot.py &
        BOT_PID=$!
        echo "   Bot PID: $BOT_PID"
    fi
fi

echo ""
echo "Services started. Waiting..."
echo ""

# Wait for any process to exit
wait -n 2>/dev/null || wait

# If one exits, kill the other
echo "A service exited. Shutting down..."
kill $API_PID 2>/dev/null || true
kill $BOT_PID 2>/dev/null || true
wait
