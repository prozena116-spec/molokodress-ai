# MOLOKODRESS AI

A lightweight Gemini-powered web chat starter for Render.

## Render settings
- Runtime: Python 3
- Build Command: `pip install -r requirements.txt`
- Start Command: `uvicorn app:app --host 0.0.0.0 --port $PORT`
- Health check: `/health`

## Environment variables
- `GEMINI_API_KEY` — required
- `GEMINI_MODEL` — optional, defaults to `gemini-2.5-flash`
- `ZERNIO_API_KEY` — optional during initial setup
- `BUFFER_API_KEY` — optional during initial setup
- `GOOGLE_DRIVE_CLIENT_ID` and `GOOGLE_DRIVE_CLIENT_SECRET` — reserved for the next Drive OAuth setup

Do not commit API keys or OAuth secrets to GitHub.

## Current stage
This starter provides a mobile-friendly chat and read-only checks for Gemini, Zernio accounts, and Buffer channels. Posting/scheduling and Google Drive OAuth are intentionally not enabled yet; those will be added and tested before any live publishing is allowed.
