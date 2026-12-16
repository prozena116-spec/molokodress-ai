"""MOLOKODRESS AI - FastAPI backend.

This version preserves the existing Gemini chat, Google Drive OAuth (PKCE),
Zernio account lookup, and Buffer channel diagnostics. It does not publish,
schedule, move, or archive social media content.
"""

from __future__ import annotations

import json
import logging
import os
import secrets
import tempfile
from pathlib import Path
from typing import Any, Literal

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field
from starlette.middleware.sessions import SessionMiddleware

from google import genai
from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow
from googleapiclient.discovery import build


# ---------------------------------------------------------------------------
# Configuration and application setup
# ---------------------------------------------------------------------------

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
logger = logging.getLogger("molokodress")

app = FastAPI(title="MOLOKODRESS AI")

SESSION_SECRET = os.getenv("SESSION_SECRET")
if not SESSION_SECRET:
    # Keeps the app bootable if the environment variable is missing, but OAuth
    # sessions will not survive a process restart. Set SESSION_SECRET in Render.
    logger.warning("SESSION_SECRET is not configured; using an ephemeral secret")
    SESSION_SECRET = secrets.token_urlsafe(32)

app.add_middleware(
    SessionMiddleware,
    secret_key=SESSION_SECRET,
    same_site="lax",
    https_only=True,
    max_age=3600,
)

templates = Jinja2Templates(directory="templates")

GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
ZERNIO_BASE = "https://zernio.com/api/v1"
BUFFER_URL = "https://api.buffer.com"
GOOGLE_SCOPES = ["https://www.googleapis.com/auth/drive.readonly"]
TOKEN_PATH = Path(os.getenv("TOKEN_PATH", "/tmp/google_token.json"))
HTTP_TIMEOUT = httpx.Timeout(30.0, connect=10.0)

SYSTEM_INSTRUCTION = """
Ты — SMM-помощник бренда MOLOKODRESS. Общайся с пользователем на русском.
Тексты публикаций по запросу создавай на украинском.

Распределение платформ:
- Zernio: Threads и TikTok.
- Buffer: YouTube Shorts и Pinterest.
- Google Drive: исходные фото и видео.

Пользовательские команды:
- «Опубликуй N» означает публикацию ровно N материалов только при наличии
  явно указанной платформы и после проверки доступных возможностей.
- «Запланируй N» означает подготовку расписания, но не утверждай, что оно
  создано, если сервер не получил подтверждение от API.

ВАЖНО О ТЕКУЩЕЙ РЕАЛИЗАЦИИ:
Сейчас доступны: Gemini-чат; проверка конфигурации подключений; чтение списка
аккаунтов Zernio; чтение организаций и каналов Buffer; проверка статуса
Google Drive; Google OAuth с PKCE и доступом только для чтения.
Поиск и скачивание исходных медиа, резервирование файлов, загрузка медиа,
создание/публикация/планирование постов и перенос файлов в архив в этой версии
НЕ реализованы. Не имитируй эти действия и не говори, что они выполнены.
YouTube Shorts linkage to a long video is also not implemented.

Не раскрывай API-ключи, токены или секреты. Не проси пользователя присылать их.
При диагностике опирайся только на переданные сервером фактические результаты.
Если API вернул ошибку, сообщи её прямо, не придумывая причину.
""".strip()


# ---------------------------------------------------------------------------
# Generic helpers
