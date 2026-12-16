import os
import json
import tempfile
import logging
import secrets
import hashlib
import base64
from pathlib import Path

import httpx

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from starlette.middleware.sessions import SessionMiddleware
from pydantic import BaseModel, Field

from google import genai
from google_auth_oauthlib.flow import Flow
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request as GoogleRequest
from googleapiclient.discovery import build


# =========================================================
# LOGGING
# =========================================================

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("molokodress")


# =========================================================
# APP
# =========================================================

app = FastAPI(title="MOLOKODRESS AI")

templates = Jinja2Templates(directory="templates")

SESSION_SECRET = os.getenv("SESSION_SECRET")

if not SESSION_SECRET:
    logger.warning("SESSION_SECRET is not configured")

app.add_middleware(
    SessionMiddleware,
    secret_key=SESSION_SECRET or secrets.token_urlsafe(48),
    same_site="lax",
    https_only=True,
    max_age=3600
)


# =========================================================
# SETTINGS
# =========================================================

GEMINI_MODEL = os.getenv(
    "GEMINI_MODEL",
    "gemini-3.5-flash-lite"
)

ZERNIO_BASE = "https://zernio.com/api/v1"
BUFFER_URL = "https://api.buffer.com"

GOOGLE_SCOPES = [
    "https://www.googleapis.com/auth/drive.readonly"
]

TOKEN_PATH = Path(
    os.getenv(
        "GOOGLE_TOKEN_PATH",
        "/tmp/google_token.json"
    )
)


# =========================================================
# SYSTEM INSTRUCTION
# =========================================================

SYSTEM_INSTRUCTION = """
Ты — MOLOKODRESS AI, рабочий помощник бренда MOLOKODRESS.

ЯЗЫК:
Общайся на русском, если пользователь не попросил другой язык.
Готовые публикационные тексты создавай на украинском.

ЦЕЛЬ:
Помогать вести контент Threads, TikTok,
YouTube Shorts и Pinterest.

ТОН:
Пиши живо, тепло, естественно и коротко.
Цель контента — продажи и вовлечение.
Не выдумывай цены, скидки, наличие, отзывы и характеристики.
Не используй давление, манипуляции, пошлость или сексуализацию.

ИНСТРУМЕНТЫ:
- Zernio: Threads и TikTok.
- Buffer: YouTube Shorts и Pinterest.
- Google Drive: исходные фото и видео.

КОМАНДЫ:
«Опубликуй N» означает немедленную публикацию
только при прямой команде.
«Запланируй N» означает планирование,
а не немедленную публикацию.

Не задавай повторных вопросов,
если платформа, действие и количество ясны.
Не сообщай об успехе без подтверждения API.

РАСПИСАНИЕ:
Threads — ориентир 10 постов в день.
TikTok — ориентир 3 публикации в день.
YouTube Shorts и Pinterest — через Buffer.
Pinterest может использовать фото и видео
после проверки совместимости.

Привязка Shorts к большому видео —
отдельная будущая задача.

GOOGLE DRIVE:
Исходники Threads и Pinterest: «moloko treds new».
Исходники TikTok и Shorts: «moloko tiktok new».

Архив Threads и Pinterest:
https://drive.google.com/drive/folders/1Lp89xY1nk_Yr9RxOm9QL7V_6KgLtFR89

Архив TikTok и Shorts:
https://drive.google.com/drive/folders/19dH_7EYuj6i4ffaaHQ-Y2SIgPUd4JCo4

Не используй повторно опубликованные
или зарезервированные файлы.
Архивируй только после подтверждённой публикации.

ТЕКУЩИЕ ВОЗМОЖНОСТИ:

Доступны:
1. Проверка подключений.
2. Чтение аккаунтов Zernio.
3. Чтение каналов Buffer.
4. Проверка Google Drive.

Google Drive работает только в режиме чтения.

Поиск исходников, загрузка, резервирование,
перемещение, архивирование, публикации
и планирование через API пока не реализованы.

Не имитируй эти действия.

ВАЖНО:
Если в сообщении передан результат проверки интеграций,
используй именно эти данные.
Не придумывай результаты.
Если данные не переданы, не утверждай,
что проверка уже выполнена.

БЕЗОПАСНОСТЬ:
Не проси API-ключи, пароли и секреты.
Секреты хранятся только в Environment Variables Render.
Не раскрывай секреты и токены.
"""


# =========================================================
# GOOGLE OAUTH
# =========================================================

def google_oauth_configured():

    return all([
        os.getenv("GOOGLE_DRIVE_CLIENT_ID"),
        os.getenv("GOOGLE_DRIVE_CLIENT_SECRET"),
        os.getenv("GOOGLE_REDIRECT_URI"),
        os.getenv("SESSION_SECRET")
    ])


def create_google_flow(state=None, code_verifier=None):

    client_id = os.getenv("GOOGLE_DRIVE_CLIENT_ID")
    client_secret = os.getenv("GOOGLE_DRIVE_CLIENT_SECRET")
    redirect_uri = os.getenv("GOOGLE_REDIRECT_URI")

    if not all([client_id, client_secret, redirect_uri]):
        raise RuntimeError(
            "Google OAuth не настроен в Render Environment."
        )

    client_config = {
        "web": {
            "client_id": client_id,
            "client_secret": client_secret,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": [redirect_uri]
        }
    }

    flow = Flow.from_client_config(
        client_config,
        scopes=GOOGLE_SCOPES,
        state=state,
        code_verifier=code_verifier
    )

    flow.redirect_uri = redirect_uri

    return flow


def generate_code_verifier():

    return secrets.token_urlsafe(64)


def save_google_credentials(credentials):

    TOKEN_PATH.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=str(TOKEN_PATH.parent),
        delete=False
    ) as file:

        file.write(credentials.to_json())
        temp_name = file.name

    os.replace(temp_name, TOKEN_PATH)


def load_google_credentials():

    if not TOKEN_PATH.exists():
        return None

    try:

        credentials = Credentials.from_authorized_user_file(
            str(TOKEN_PATH),
            GOOGLE_SCOPES
        )

        if credentials.expired and credentials.refresh_token:

            credentials.refresh(GoogleRequest())

            save_google_credentials(credentials)

        if not credentials.valid:
            return None

        return credentials

    except Exception:

        logger.exception("GOOGLE CREDENTIALS ERROR")

        return None


def get_drive_service(credentials):

    return build(
        "drive",
        "v3",
        credentials=credentials,
        cache_discovery=False
    )


# =========================================================
# GOOGLE AUTH START
# =========================================================

@app.get("/auth/google")
async def google_auth(request: Request):

    if not google_oauth_configured():

        return HTMLResponse(
            "Google OAuth не настроен. Проверь Environment Variables Render.",
            status_code=503
        )

    try:

        # Создаём отдельный PKCE verifier для этой авторизации.
        code_verifier = generate_code_verifier()

        flow = create_google_flow(
            code_verifier=code_verifier
        )

        authorization_url, state = flow.authorization_url(
            access_type="offline",
            include_granted_scopes="true",
            prompt="consent"
        )

        # Сохраняем оба значения в серверной сессии.
        request.session["google_oauth_state"] = state
        request.session["google_code_verifier"] = code_verifier

        logger.info("GOOGLE OAUTH STARTED")

        return RedirectResponse(
            authorization_url,
            status_code=307
        )

    except Exception:

        logger.exception("GOOGLE AUTH START ERROR")

        return HTMLResponse(
            "Не удалось начать авторизацию Google.",
            status_code=500
        )


# =========================================================
# GOOGLE AUTH CALLBACK
# =========================================================

@app.get("/auth/google/callback")
async def google_callback(request: Request):

    expected_state = request.session.get(
        "google_oauth_state"
    )

    received_state = request.query_params.get(
        "state"
    )

    code_verifier = request.session.get(
        "google_code_verifier"
    )

    if not expected_state or expected_state != received_state:

        logger.error("GOOGLE OAUTH STATE MISMATCH")

        request.session.pop("google_oauth_state", None)
        request.session.pop("google_code_verifier", None)

        return HTMLResponse(
            "Ошибка проверки OAuth state. Начни подключение заново.",
            status_code=400
        )

    if not code_verifier:

        logger.error("GOOGLE OAUTH CODE VERIFIER MISSING")

        request.session.pop("google_oauth_state", None)
        request.session.pop("google_code_verifier", None)

        return HTMLResponse(
            "Сессия авторизации устарела. Начни подключение Google Drive заново.",
            status_code=400
        )

    if request.query_params.get("error"):

        logger.error(
            "GOOGLE OAUTH ERROR: %s",
            request.query_params.get("error")
        )

        request.session.pop("google_oauth_state", None)
        request.session.pop("google_code_verifier", None)

        return HTMLResponse(
            "Google не завершил авторизацию.",
            status_code=400
        )

    try:

        flow = create_google_flow(
            state=expected_state,
            code_verifier=code_verifier
        )

        # Передаём сохранённый PKCE verifier
        # обратно в OAuth flow.
        flow.fetch_token(
            authorization_response=str(request.url)
        )

        credentials = flow.credentials

        save_google_credentials(credentials)

        # Удаляем временные данные только после успеха.
        request.session.pop("google_oauth_state", None)
        request.session.pop("google_code_verifier", None)

        logger.info("GOOGLE OAUTH COMPLETED SUCCESSFULLY")

        return RedirectResponse(
            "/",
            status_code=303
        )

    except Exception:

        logger.exception("GOOGLE CALLBACK ERROR")

        request.session.pop("google_oauth_state", None)
        request.session.pop("google_code_verifier", None)

        return HTMLResponse(
            "Не удалось завершить авторизацию Google. Проверь Render Logs.",
            status_code=500
        )


# =========================================================
# GOOGLE DRIVE STATUS
# =========================================================

@app.get("/api/drive/status")
async def google_drive_status():

    if not google_oauth_configured():

        return {
            "connected": False,
            "error": "Google OAuth не настроен"
        }

    credentials = load_google_credentials()

    if not credentials:

        return {
            "connected": False
        }

    try:

        service = get_drive_service(credentials)

        service.files().list(
            pageSize=1,
            fields="files(id)"
        ).execute()

        return {
            "connected": True
        }

    except Exception:

        logger.exception("GOOGLE DRIVE STATUS ERROR")

        return {
            "connected": False,
            "error": "Google Drive не подтвердил доступ."
        }


# =========================================================
# ZERNIO
# =========================================================

async def zernio_get(path: str):

    key = os.getenv("ZERNIO_API_KEY")

    if not key:

        return {
            "connected": False,
            "error": "ZERNIO_API_KEY не настроен"
        }

    async with httpx.AsyncClient(timeout=25) as client:

        response = await client.get(
            f"{ZERNIO_BASE}{path}",
            headers={
                "Authorization": f"Bearer {key}"
            }
        )

        response.raise_for_status()

        return response.json()


async def get_zernio_accounts():

    return await zernio_get("/accounts")


# =========================================================
# BUFFER
# =========================================================

async def buffer_graphql(query: str):

    key = os.getenv("BUFFER_API_KEY")

    if not key:

        return {
            "connected": False,
            "error": "BUFFER_API_KEY не настроен"
        }

    async with httpx.AsyncClient(timeout=25) as client:

        response = await client.post(
            BUFFER_URL,
            headers={
                "Authorization": f"Bearer {key}",
                "Content-Type": "application/json"
            },
            json={
                "query": query
            }
        )

        response.raise_for_status()

        data = response.json()

        if data.get("errors"):

            return {
                "error": data["errors"]
            }

        return data.get("data", data)


async def get_buffer_channels():

    return await buffer_graphql("""
        query GetChannels {
            account {
                organizations {
                    id
                    name
                    channels {
                        id
                        name
                        service
                        type
                    }
                }
            }
        }
    """)


# =========================================================
# CONNECTION CHECKS
# =========================================================

async def check_connections():

    drive_status = await google_drive_status()

    return {
        "gemini": bool(os.getenv("GEMINI_API_KEY")),
        "zernio": bool(os.getenv("ZERNIO_API_KEY")),
        "buffer": bool(os.getenv("BUFFER_API_KEY")),
        "google_drive": drive_status.get("connected", False)
    }


# =========================================================
# SERVER-SIDE TOOL ROUTER
# =========================================================

async def get_requested_data(message: str):

    text = message.lower()

    result = {}

    connection_words = [
        "проверь подключения",
        "проверь подключение",
        "проверить подключения",
        "статус подключений",
        "состояние подключений",
        "check connections",
        "проверь интеграции"
    ]

    account_words = [
        "аккаунты zernio",
        "аккаунты зернио",
        "аккаунты threads",
        "аккаунты тикток",
        "список аккаунтов",
        "какие аккаунты подключены",
        "покажи аккаунты"
    ]

    buffer_words = [
        "каналы buffer",
        "каналы буфер",
        "каналы ютуб",
        "каналы pinterest",
        "покажи каналы",
        "список каналов"
    ]

    if any(word in text for word in connection_words):

        try:

            result["connections"] = await check_connections()

        except Exception as error:

            logger.exception("CONNECTION CHECK ERROR")

            result["connections_error"] = str(error)[:500]

    if any(word in text for word in account_words):

        try:

            result["zernio_accounts"] = await get_zernio_accounts()

        except Exception as error:

            logger.exception("ZERNIO ACCOUNTS ERROR")

            result["zernio_accounts_error"] = str(error)[:500]

    if any(word in text for word in buffer_words):

        try:

            result["buffer_channels"] = await get_buffer_channels()

        except Exception as error:

            logger.exception("BUFFER CHANNELS ERROR")

            result["buffer_channels_error"] = str(error)[:500]

    return result


# =========================================================
# CHAT MODEL
# =========================================================

class ChatBody(BaseModel):

    message: str

    history: list = Field(
        default_factory=list
    )


def build_chat_contents(history, message, integration_data):

    contents = []

    for item in history[-12:]:

        if not isinstance(item, dict):
            continue

        role = item.get("role")
        message_text = item.get("text", "")

        if role in ("user", "model") and message_text:

            contents.append({
                "role": role,
                "parts": [
                    {
                        "text": str(message_text)
                    }
                ]
            })

    current_message = message

    if integration_data:

        current_message += (
            "\n\n[РЕЗУЛЬТАТЫ РЕАЛЬНОЙ ПРОВЕРКИ ИНТЕГРАЦИЙ]\n"
            + json.dumps(
                integration_data,
                ensure_ascii=False,
                indent=2,
                default=str
            )
            + "\n\nИспользуй эти данные в ответе. "
            "Не выдумывай результаты."
        )

    contents.append({
        "role": "user",
        "parts": [
            {
                "text": current_message
            }
        ]
    })

    return contents


# =========================================================
# WEB ROUTES
# =========================================================

@app.get("/", response_class=HTMLResponse)
async def home(request: Request):

    return templates.TemplateResponse(
        "index.html",
        {
            "request": request
        }
    )


@app.get("/health")
async def health():

    return {
        "ok": True,
        "app": "MOLOKODRESS AI"
    }


# =========================================================
# CHAT API
# =========================================================

@app.post("/api/chat")
async def chat(body: ChatBody):

    api_key = os.getenv("GEMINI_API_KEY")

    if not api_key:

        return JSONResponse(
            {
                "reply": (
                    "Не настроен GEMINI_API_KEY "
                    "в Render → Environment."
                ),
                "error": "GEMINI_API_KEY is missing"
            },
            status_code=503
        )

    try:

        logger.info(
            "Gemini request started. Model: %s",
            GEMINI_MODEL
        )

        integration_data = await get_requested_data(
            body.message
        )

        client = genai.Client(
            api_key=api_key
        )

        contents = build_chat_contents(
            body.history,
            body.message,
            integration_data
        )

        response = client.models.generate_content(
            model=GEMINI_MODEL,
            contents=contents,
            config={
                "system_instruction": SYSTEM_INSTRUCTION,
                "temperature": 0.3
            }
        )

        answer = response.text

        if not answer:

            answer = (
                "Gemini получил запрос, "
                "но не сформировал текстовый ответ."
            )

        logger.info("Gemini request completed successfully")

        return {
            "reply": answer
        }

    except Exception as error:

        logger.exception("GEMINI API ERROR")

        return JSONResponse(
            {
                "reply": "Ошибка Gemini/API.",
                "error": str(error)[:1000]
            },
            status_code=500
        )
