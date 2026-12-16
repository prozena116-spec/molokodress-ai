?variant="standard" id="83621" title="Полный исправленный app.py"}
```python
import os
import json
import tempfile
import httpx
import logging

from pathlib import Path
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware
from pydantic import BaseModel, Field

from google import genai
from google.genai import types
from google_auth_oauthlib.flow import Flow
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request as GoogleRequest
from googleapiclient.discovery import build


# -------------------------
# LOGGING
# -------------------------

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s"
)

logger = logging.getLogger("molokodress-ai")


# -------------------------
# APPLICATION
# -------------------------

app = FastAPI(title="MOLOKODRESS AI")
templates = Jinja2Templates(directory="templates")

app.add_middleware(
    SessionMiddleware,
    secret_key=os.getenv(
        "SESSION_SECRET",
        "temporary-session-secret-change-me"
    ),
    same_site="lax",
    https_only=True
)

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
    os.getenv("GOOGLE_TOKEN_PATH", "/tmp/google_token.json")
)


SYSTEM_INSTRUCTION = """
Ты — MOLOKODRESS AI, резервный рабочий помощник бренда MOLOKODRESS.
Общайся на русском, если пользователь не попросил другой язык.
Готовые публикационные тексты создавай на украинском.

ЦЕЛЬ
Помогать вести контент Threads, TikTok, YouTube Shorts и Pinterest.
Claude может быть основным помощником, Gemini — резервным.
Не утверждай, что видишь историю Claude.

ТОН
Пиши живо, тепло, естественно и коротко.
Цель контента — продажи и вовлечение.
Не выдумывай цены, скидки, наличие, отзывы, характеристики и обещания.
Не используй давление, манипуляции, пошлость или сексуализацию.

ИНСТРУМЕНТЫ
- Zernio: Threads и TikTok.
- Buffer: YouTube Shorts и Pinterest.
- Google Drive: исходные фото и видео.

КОМАНДЫ
«Опубликуй N» означает немедленную публикацию только при прямой команде.
«Запланируй N» означает планирование, а не немедленную публикацию.
Не задавай повторных вопросов, если платформа, действие и количество ясны.
Не сообщай об успехе без подтверждения API.

РАСПИСАНИЕ
Threads — ориентир 10 постов в день с интервалом около часа.
TikTok — ориентир 3 публикации в день: 12:00, 16:00, 20:00.
YouTube Shorts и Pinterest — через Buffer.
Pinterest может использовать фото и видео после проверки совместимости.
Привязка Shorts к большому видео — отдельная будущая задача.

GOOGLE DRIVE
Исходники Threads и Pinterest: «moloko treds new».
Исходники TikTok и Shorts: «moloko tiktok new».
Архив Threads и Pinterest:
https://drive.google.com/drive/folders/1Lp89xY1nk_Yr9RxOm9QL7V_6KgLtFR89
Архив TikTok и Shorts:
https://drive.google.com/drive/folders/19dH_7EYuj6i4ffaaHQ-Y2SIgPUd4JCo4

Не используй повторно опубликованные или зарезервированные файлы.
После планирования резервируй файл, но не архивируй.
Архивируй только после подтверждённой публикации.
Не перемещай файл при ошибке публикации.

ТЕКУЩИЕ ВОЗМОЖНОСТИ
Сейчас доступны:
1. Проверка настроек интеграций.
2. Чтение аккаунтов Zernio.
3. Чтение каналов Buffer.
4. Проверка подключения Google Drive.

Google Drive пока работает только в режиме чтения.
Поиск исходников, загрузка, резервирование, перемещение,
архивирование, публикации и планирование через API ещё не реализованы.
Не имитируй эти действия.

БЕЗОПАСНОСТЬ
Не проси API-ключи, пароли и секреты в чате.
Секреты хранятся только в Environment Variables Render.
Не раскрывай секреты и токены.
"""


# -------------------------
# GOOGLE DRIVE OAUTH
# -------------------------

def google_oauth_configured():
    return all([
        os.getenv("GOOGLE_DRIVE_CLIENT_ID"),
        os.getenv("GOOGLE_DRIVE_CLIENT_SECRET"),
        os.getenv("GOOGLE_REDIRECT_URI"),
        os.getenv("SESSION_SECRET")
    ])


def create_google_flow(state=None):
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
        state=state
    )

    flow.redirect_uri = redirect_uri
    return flow


def save_google_credentials(credentials):
    TOKEN_PATH.parent.mkdir(parents=True, exist_ok=True)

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


@app.get("/auth/google")
async def google_auth(request: Request):
    if not google_oauth_configured():
        return HTMLResponse(
            "Google OAuth не настроен. Проверь Environment Variables Render.",
            status_code=503
        )

    try:
        flow = create_google_flow()

        authorization_url, state = flow.authorization_url(
            access_type="offline",
            include_granted_scopes="true",
            prompt="consent"
        )

        request.session["google_oauth_state"] = state

        return RedirectResponse(authorization_url)

    except Exception:
        logger.exception("GOOGLE AUTH START ERROR")

        return HTMLResponse(
            "Не удалось начать авторизацию Google. Проверь настройки OAuth.",
            status_code=500
        )


@app.get("/auth/google/callback")
async def google_callback(request: Request):
    expected_state = request.session.get("google_oauth_state")
    received_state = request.query_params.get("state")

    if (
        not expected_state
        or not received_state
        or expected_state != received_state
    ):
        request.session.pop("google_oauth_state", None)

        return HTMLResponse(
            "Ошибка проверки OAuth state. Начни подключение заново.",
            status_code=400
        )

    request.session.pop("google_oauth_state", None)

    if request.query_params.get("error"):
        return HTMLResponse(
            "Google не завершил авторизацию. Попробуй подключить аккаунт снова.",
            status_code=400
        )

    try:
        flow = create_google_flow(state=expected_state)

        flow.fetch_token(
            authorization_response=str(request.url)
        )

        credentials = flow.credentials
        save_google_credentials(credentials)

        return RedirectResponse("/", status_code=303)

    except Exception:
        logger.exception("GOOGLE CALLBACK ERROR")

        return HTMLResponse(
            "Не удалось завершить авторизацию Google. Проверь redirect URI и настройки OAuth.",
            status_code=500
        )


@app.get("/api/drive/status")
async def google_drive_status():
    if not google_oauth_configured():
        return {
            "connected": False,
            "error": "Google OAuth не настроен"
        }

    credentials = load_google_credentials()

    if not credentials:
        return {"connected": False}

    try:
        service = get_drive_service(credentials)

        service.files().list(
            pageSize=1,
            fields="files(id)"
        ).execute()

        return {"connected": True}

    except Exception:
        logger.exception("GOOGLE DRIVE STATUS ERROR")

        return {
            "connected": False,
            "error": "Google Drive не подтвердил доступ. Возможно, требуется повторная авторизация."
        }


# -------------------------
# ZERNIO И BUFFER
# -------------------------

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
            json={"query": query}
        )

        response.raise_for_status()
        data = response.json()

        if data.get("errors"):
            return {"error": data["errors"]}

        return data.get("data", data)


async def check_connections():
    drive_status = await google_drive_status()

    return {
        "gemini": bool(os.getenv("GEMINI_API_KEY")),
        "zernio": bool(os.getenv("ZERNIO_API_KEY")),
        "buffer": bool(os.getenv("BUFFER_API_KEY")),
        "google_drive": drive_status.get("connected", False)
    }


async def get_zernio_accounts():
    return await zernio_get("/accounts")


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


# -------------------------
# GEMINI FUNCTIONS
# -------------------------

TOOL_DECLARATIONS = [
    types.FunctionDeclaration(
        name="check_connections",
        description="Проверить реальные подключения интеграций.",
        parameters=types.Schema(
            type=types.Type.OBJECT,
            properties={}
        )
    ),
    types.FunctionDeclaration(
        name="get_zernio_accounts",
        description="Получить подключённые аккаунты Zernio.",
        parameters=types.Schema(
            type=types.Type.OBJECT,
            properties={}
        )
    ),
    types.FunctionDeclaration(
        name="get_buffer_channels",
        description="Получить организации и каналы Buffer.",
        parameters=types.Schema(
            type=types.Type.OBJECT,
            properties={}
        )
    )
]


FUNCTIONS = {
    "check_connections": check_connections,
    "get_zernio_accounts": get_zernio_accounts,
    "get_buffer_channels": get_buffer_channels
}


class ChatBody(BaseModel):
    message: str
    history: list = Field(default_factory=list)


# -------------------------
# WEB ROUTES
# -------------------------

@app.get("/", response_class=HTMLResponse)
async def home(request: Request):
    return templates.TemplateResponse(
        "index.html",
        {"request": request}
    )


@app.get("/health")
async def health():
    return {
        "ok": True,
        "app": "MOLOKODRESS AI"
    }


# -------------------------
# CHAT
# -------------------------

@app.post("/api/chat")
async def chat(body: ChatBody):
    api_key = os.getenv("GEMINI_API_KEY")

    if not api_key:
        logger.error("GEMINI_API_KEY IS NOT CONFIGURED")

        return JSONResponse(
            {
                "reply": "Не настроен GEMINI_API_KEY в Render → Environment."
            },
            status_code=503
        )

    try:
        logger.info(
            "Gemini request started. Model: %s",
            GEMINI_MODEL
        )

        client = genai.Client(api_key=api_key)

        contents = []

        for item in body.history[-12:]:
            role = item.get("role")
            text = item.get("text", "")

            if role in ("user", "model") and text:
                contents.append(
                    types.Content(
                        role=role,
                        parts=[
                            types.Part(text=text)
                        ]
                    )
                )

        contents.append(
            types.Content(
                role="user",
                parts=[
                    types.Part(text=body.message)
                ]
            )
        )

        response = client.models.generate_content(
            model=GEMINI_MODEL,
            contents=contents,
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_INSTRUCTION,
                tools=[
                    types.Tool(
                        function_declarations=TOOL_DECLARATIONS
                    )
                ],
                temperature=0.3
            )
        )

        if response.function_calls:
            call_results = []

            for call in response.function_calls:
                function = FUNCTIONS.get(call.name)

                if not function:
                    result = {
                        "error": "Инструмент недоступен"
                    }
                else:
                    try:
                        result = await function()

                    except Exception:
                        logger.exception(
                            "FUNCTION EXECUTION ERROR: %s",
                            call.name
                        )

                        result = {
                            "error": "Не удалось получить ответ от сервиса."
                        }

                call_results.append(
                    types.Part.from_function_response(
                        name=call.name,
                        response=result
                    )
                )

            followup = client.models.generate_content(
                model=GEMINI_MODEL,
                contents=contents + [
                    response.candidates[0].content,
                    types.Content(
                        role="user",
                        parts=call_results
                    )
                ],
                config=types.GenerateContentConfig(
                    system_instruction=SYSTEM_INSTRUCTION,
                    temperature=0.3
                )
            )

            return {
                "reply": followup.text or
                "Сервисы ответили, но Gemini не сформировал текст."
            }

        logger.info("Gemini request completed successfully")

        return {
            "reply": response.text or
            "Не удалось получить текстовый ответ."
        }

    except Exception as e:
        logger.exception("GEMINI API ERROR")

        return JSONResponse(
            {
                "reply": "Ошибка Gemini/API.",
                "error": str(e)[:1000]
            },
            status_code=500
        )
```
