import os
import json
import httpx
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from google import genai
from google.genai import types

app = FastAPI(title="MOLOKODRESS AI")
templates = Jinja2Templates(directory="templates")

GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
ZERNIO_BASE = "https://zernio.com/api/v1"
BUFFER_URL = "https://api.buffer.com"

SYSTEM_INSTRUCTION = """
Ты — рабочий помощник MOLOKODRESS. Отвечай по-русски, а публикационные тексты
создавай на украинском, если пользователь не попросил другой язык.
Соблюдай правила бренда и никогда не выдумывай статусы публикаций.
Сейчас доступны только инструменты проверки подключений и чтения аккаунтов/каналов.
Не утверждай, что что-либо опубликовано или запланировано, если API этого не подтвердил.
Если пользователь просит опубликовать или запланировать, объясни, что сначала нужно
завершить подключение и проверку инструментов публикации.
"""

async def zernio_get(path: str):
    key = os.getenv("ZERNIO_API_KEY")
    if not key:
        return {"connected": False, "error": "ZERNIO_API_KEY не настроен"}
    async with httpx.AsyncClient(timeout=25) as client:
        r = await client.get(f"{ZERNIO_BASE}{path}", headers={"Authorization": f"Bearer {key}"})
        r.raise_for_status()
        return r.json()

async def buffer_graphql(query: str):
    key = os.getenv("BUFFER_API_KEY")
    if not key:
        return {"connected": False, "error": "BUFFER_API_KEY не настроен"}
    async with httpx.AsyncClient(timeout=25) as client:
        r = await client.post(BUFFER_URL, headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json"
        }, json={"query": query})
        r.raise_for_status()
        data = r.json()
        if data.get("errors"):
            return {"error": data["errors"]}
        return data.get("data", data)

async def check_connections():
    result = {
        "gemini": bool(os.getenv("GEMINI_API_KEY")),
        "zernio": bool(os.getenv("ZERNIO_API_KEY")),
        "buffer": bool(os.getenv("BUFFER_API_KEY")),
        "google_drive": bool(os.getenv("GOOGLE_DRIVE_CLIENT_ID") and os.getenv("GOOGLE_DRIVE_CLIENT_SECRET"))
    }
    return result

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

TOOL_DECLARATIONS = [
    types.FunctionDeclaration(
        name="check_connections",
        description="Проверить, какие интеграции настроены в приложении.",
        parameters=types.Schema(type=types.Type.OBJECT, properties={})
    ),
    types.FunctionDeclaration(
        name="get_zernio_accounts",
        description="Получить реальные подключённые социальные аккаунты из Zernio.",
        parameters=types.Schema(type=types.Type.OBJECT, properties={})
    ),
    types.FunctionDeclaration(
        name="get_buffer_channels",
        description="Получить реальные организации и каналы Buffer.",
        parameters=types.Schema(type=types.Type.OBJECT, properties={})
    )
]

FUNCTIONS = {
    "check_connections": check_connections,
    "get_zernio_accounts": get_zernio_accounts,
    "get_buffer_channels": get_buffer_channels,
}

class ChatBody(BaseModel):
    message: str
    history: list = []

@app.get("/", response_class=HTMLResponse)
async def home(request: Request):
    return templates.TemplateResponse("index.html", {"request": request})

@app.get("/health")
async def health():
    return {"ok": True, "app": "MOLOKODRESS AI"}

@app.post("/api/chat")
async def chat(body: ChatBody):
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        return JSONResponse({"reply": "Не настроен GEMINI_API_KEY в Render → Environment."}, status_code=503)
    try:
        client = genai.Client(api_key=api_key)
        contents = []
        for item in body.history[-12:]:
            role = item.get("role")
            text = item.get("text", "")
            if role in ("user", "model") and text:
                contents.append(types.Content(role=role, parts=[types.Part(text=text)]))
        contents.append(types.Content(role="user", parts=[types.Part(text=body.message)]))
        response = client.models.generate_content(
            model=GEMINI_MODEL,
            contents=contents,
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_INSTRUCTION,
                tools=[types.Tool(function_declarations=TOOL_DECLARATIONS)],
                temperature=0.3
            )
        )
        # Run only explicitly declared read-only tools in this first setup stage.
        if response.function_calls:
            call_results = []
            for call in response.function_calls:
                fn = FUNCTIONS.get(call.name)
                if not fn:
                    call_results.append(types.Part.from_function_response(
                        name=call.name, response={"error": "Инструмент недоступен"}))
                    continue
                try:
                    result = await fn()
                except Exception as exc:
                    result = {"error": str(exc)}
                call_results.append(types.Part.from_function_response(name=call.name, response=result))
            followup = client.models.generate_content(
                model=GEMINI_MODEL,
                contents=contents + [
                    response.candidates[0].content,
                    types.Content(role="user", parts=call_results)
                ],
                config=types.GenerateContentConfig(system_instruction=SYSTEM_INSTRUCTION, temperature=0.3)
            )
            return {"reply": followup.text or "Получил ответ от сервисов, но Gemini не сформировал текст."}
        return {"reply": response.text or "Не удалось получить текстовый ответ."}
    except Exception as exc:
        return JSONResponse({"reply": f"Ошибка Gemini/API: {exc}"}, status_code=500)
