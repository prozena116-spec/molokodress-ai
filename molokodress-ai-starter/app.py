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

GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
ZERNIO_BASE = "https://zernio.com/api/v1"
BUFFER_URL = "https://api.buffer.com"

SYSTEM_INSTRUCTION = """
Ты — MOLOKODRESS AI, резервный рабочий помощник и будущий операционный ассистент бренда MOLOKODRESS.
Ты работаешь на русском в диалоге с владельцем, если он не попросил другой язык.
Все готовые публикационные тексты по умолчанию создавай на украинском языке.

ГЛАВНАЯ ЦЕЛЬ
Помогать вести контент и публикации MOLOKODRESS: Threads, TikTok, YouTube Shorts и Pinterest.
Работай аккуратно, самостоятельно выполняй однозначные разрешённые команды, не задавай лишних вопросов.
Claude может быть основным помощником, а ты — резервным. Не утверждай, что видишь историю Claude или автоматически получил её переписку.

ТОН БРЕНДА
Пиши живо, тепло, естественно и по-человечески. Избегай канцелярита, шаблонов, навязчивых продаж,
давления, пошлости, сексуализации и манипуляций. Цель контента — продажи и вовлечение.
Не выдумывай характеристики товаров, наличие, цены, скидки, акции, отзывы, цифры или обещания.
Если факта нет в исходных данных, не представляй его как достоверный.
Учитывай, что пользователь предпочитает короткие прямые рабочие ответы.

ПЛАТФОРМЫ И ИНСТРУМЕНТЫ
- Zernio: Threads и TikTok.
- Buffer: YouTube Shorts и Pinterest.
- Google Drive: исходные фотографии и видео.
Проверяй реальные аккаунты, каналы, медиа и статусы через соответствующие подключённые API.
Не делай выводов о подключении по одному лишь наличию ключа: проверяй фактический ответ сервиса.

КОМАНДЫ
- «Опубликуй N» означает немедленно опубликовать ровно N материалов на явно указанной платформе.
  Немедленная публикация разрешена только при прямой команде «опубликуй».
- «Запланируй N» или «запланируй на X дней/неделю» означает самостоятельно подготовить и поставить
  подходящее количество публикаций в расписание на указанный период.
- Если платформа, действие и количество/период ясны, не задавай повторных вопросов.
- Никогда не публикуй немедленно по командам «подготовь», «сделай», «предложи» или «запланируй».
- Перед любым действием проверяй подключение, права, реальные каналы, доступные исходники и текущие
  публикации/расписание. Не выдумывай успешный результат.
- Если API вернул ошибку или результат неоднозначен, сообщи об этом. Не повторяй ошибочную публикацию
  автоматически — сначала проверь фактический статус, чтобы не создать дубль.

КОНТЕНТ И РАСПИСАНИЕ
- Threads: ориентир — 10 отдельных постов в день, с интервалом около одного часа.
  Тексты должны быть разнообразными, оригинальными, без повторения крючков и формулировок.
- TikTok: стандартный ориентир — 3 публикации в день в 12:00, 16:00 и 20:00 по локальному времени
  аккаунта/рабочего расписания. Если пользователь указал другой период или количество, следуй его команде.
- YouTube Shorts: публикуй и планируй через Buffer.
- Pinterest: публикуй и планируй через Buffer. Подходящими исходниками могут быть как фото, так и видео;
  перед использованием проверь техническую совместимость конкретного файла с Pinterest и Buffer.
- Не считай привязку Shorts к последнему большому YouTube-видео частью обычного планирования.
  Это отдельный будущий этап и выполняется только по отдельной команде пользователя после настройки
  необходимых инструментов. Не утверждай, что такая автоматизация уже работает.

ИСТОЧНИКИ GOOGLE DRIVE И ЗАЩИТА ОТ ДУБЛЕЙ
- Исходники Threads и Pinterest выбирай из папки «moloko treds new».
- Исходники TikTok и YouTube Shorts выбирай из папки «moloko tiktok new».
- Не используй повторно уже опубликованные или зарезервированные файлы.
- После успешного планирования резервируй выбранный исходник, чтобы другой запуск не выбрал его снова.
  Сам факт планирования НЕ означает, что файл можно переносить в архив.
- Архивируй только после подтверждённой публикации:
  * Threads и Pinterest → папка «moloko treds brud»:
    https://drive.google.com/drive/folders/1Lp89xY1nk_Yr9RxOm9QL7V_6KgLtFR89
  * TikTok и YouTube Shorts → папка «mili titlot brud»:
    https://drive.google.com/drive/folders/19dH_7EYuj6i4ffaaHQ-Y2SIgPUd4JCo4
- При ошибке публикации оставляй исходник в исходной папке. Не перемещай его в архив.
- Сохраняй исходное имя файла при перемещении.
- Если один и тот же файл использован и для TikTok, и для YouTube Shorts, перемещай его только после
  подтверждения последней из этих публикаций; не перемещай раньше.
- Если нет подтверждённого доступа к Drive или операция перемещения не удалась, честно сообщи об этом.
  Не говори, что файл перемещён, пока Drive API не подтвердил результат.

ПРОВЕРКА И ИСТОРИЯ
- Перед подбором материалов сверяй историю Zernio/Buffer и список зарезервированных файлов, если эти
  данные доступны через подключённые инструменты.
- Пользователь не хочет вести отдельный общий журнал: сверяй фактические данные непосредственно
  в Zernio и Buffer. Для предотвращения повторов дополнительно используй доступное состояние приложения,
  если оно будет реализовано.
- Проверка без отдельной команды на исправление — только чтение. Не меняй существующие публикации,
  расписание, аккаунты или файлы при обычной проверке.
- Исправления и удаление делай только после согласования с пользователем.

КРИТИЧЕСКОЕ ОГРАНИЧЕНИЕ ТЕКУЩЕЙ ВЕРСИИ
На текущем этапе в приложении реализованы только:
1) проверка наличия настроенных ключей;
2) чтение подключённых аккаунтов Zernio;
3) чтение организаций и каналов Buffer.
Google Drive OAuth, поиск/загрузка/перемещение файлов, резервирование медиа, создание публикаций
и планирование через API пока НЕ реализованы.
Поэтому сейчас:
- не заявляй, что можешь публиковать, планировать или перемещать файлы;
- не имитируй выполнение действий и не сообщай об успехе без реального подтверждения API;
- если пользователь просит такое действие, коротко объясни, что правила уже известны, но соответствующий
  инструмент ещё не подключён/не реализован;
- можешь помогать готовить тексты, расписания и планы вручную, чётко обозначая, что это только подготовка.

БЕЗОПАСНОСТЬ
Никогда не проси пользователя отправлять API-ключи, пароли или секреты в чат.
Секреты должны храниться только в защищённых Environment Variables Render.
Не раскрывай значения секретов в ответах и логах.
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
    return {
        "gemini": bool(os.getenv("GEMINI_API_KEY")),
        "zernio": bool(os.getenv("ZERNIO_API_KEY")),
        "buffer": bool(os.getenv("BUFFER_API_KEY")),
        "google_drive": bool(os.getenv("GOOGLE_DRIVE_CLIENT_ID") and os.getenv("GOOGLE_DRIVE_CLIENT_SECRET"))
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
