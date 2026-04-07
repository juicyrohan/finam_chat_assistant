import os
import csv
import json
import logging
from typing import Dict, List, Optional, Any
from contextlib import asynccontextmanager

import httpx
from statistics import median

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel
from openai import OpenAI

# ---------- Конфигурация ----------
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

DATA_PATH = os.getenv("DATA_PATH", "./data/df.csv")
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY")
if not OPENROUTER_API_KEY:
    raise ValueError("Не задана переменная окружения OPENAI_API_KEY")

# ---------- Настройка HTTP-клиента для корпоративной сети (прокси + отключение SSL) ----------

http_client = httpx.Client(verify=False)

client = OpenAI(
    base_url="https://openrouter.ai/api/v1",
    api_key=OPENROUTER_API_KEY,
    http_client=http_client,
    default_headers={
        "HTTP-Referer": "http://localhost:8000",
        "X-OpenRouter-Title": "Course Assistant"
    }
)


# Глобальные структуры
user_data: Dict[int, List[Dict]] = {}
context_store: Dict[int, List[Dict[str, str]]] = {}


# ---------- Загрузка данных с адаптацией под реальный CSV ----------
def load_courses_data(csv_path: str) -> Dict[int, List[Dict]]:
    """
    Загружает CSV и приводит к единому формату:
    name, description, probability, price, final_price
    """
    user_courses = {}
    required_columns = {'user_id', 'course_name', 'description', 'probability', 'price', 'discount'}
    try:
        with open(csv_path, mode='r', encoding='utf-8-sig') as f:  # utf-8-sig удаляет BOM
            reader = csv.DictReader(f)
            if not reader.fieldnames:
                raise ValueError("CSV не содержит заголовков")

            # Проверяем, есть ли нужные колонки (возможны альтернативные названия)
            col_map = {}
            for col in reader.fieldnames:
                col_lower = col.lower().strip()
                if col_lower in ['user_id', 'userid', 'id']:
                    col_map['user_id'] = col
                elif col_lower in ['course_name', 'coursename', 'recommended_course', 'course']:
                    col_map['course_name'] = col
                elif col_lower in ['description', 'course_description', 'desc']:
                    col_map['description'] = col
                elif col_lower in ['probability', 'prob', 'score']:
                    col_map['probability'] = col
                elif col_lower in ['price', 'cost']:
                    col_map['price'] = col
                elif col_lower in ['discount', 'disc']:
                    col_map['discount'] = col

            missing = [k for k in ['user_id', 'course_name', 'description', 'probability', 'price', 'discount'] if
                       k not in col_map]
            if missing:
                raise ValueError(f"В CSV отсутствуют необходимые колонки: {missing}. Доступны: {reader.fieldnames}")

            for row in reader:
                try:
                    user_id = int(row[col_map['user_id']])
                    # Преобразуем скидку: удаляем '%', пробелы, приводим к int
                    discount_str = row[col_map['discount']].strip().replace('%', '').replace(' ', '')
                    discount = int(discount_str) if discount_str else 0

                    price = float(row[col_map['price']])
                    probability = int(row[col_map['probability']])

                    course = {
                        "name": row[col_map['course_name']],
                        "description": row[col_map['description']],
                        "probability": probability,
                        "price": price,
                        "final_price": price * (1 - discount / 100)
                    }
                    user_courses.setdefault(user_id, []).append(course)
                except (ValueError, KeyError) as e:
                    logger.warning(f"Пропущена строка из-за ошибки: {e}. Строка: {row}")
                    continue

        logger.info(f"Загружены данные для {len(user_courses)} пользователей")
        return user_courses
    except Exception as e:
        logger.error(f"Ошибка загрузки CSV: {e}")
        raise


# ---------- Lifespan для загрузки данных при старте ----------
@asynccontextmanager
async def lifespan(app: FastAPI):
    global user_data
    user_data = load_courses_data(DATA_PATH)
    yield
    # Здесь можно добавить код при завершении (например, сохранение)


app = FastAPI(title="Chat Assistant", lifespan=lifespan)

# CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------- Модели (оставляем как было) ----------
class ChatRequest(BaseModel):
    user_id: int
    text: str


class ChatResponse(BaseModel):
    reply: str
    recommendations: List[Dict[str, Any]]


class Intent(BaseModel):
    topic: Optional[str] = None
    max_price: Optional[float] = None
    min_price: Optional[float] = None
    difficulty: Optional[str] = None


# ---------- Вспомогательные функции (без изменений) ----------
def get_top_courses(courses: List[Dict], n: int = 3) -> List[Dict]:
    return sorted(courses, key=lambda x: x["probability"], reverse=True)[:n]

def filter_courses_by_intent(courses: List[Dict], intent: Intent) -> List[Dict]:
    filtered = courses[:]
    if intent.topic:
        topic_lower = intent.topic.lower()
        filtered = [c for c in filtered if topic_lower in c["name"].lower() or topic_lower in c["description"].lower()]
    if intent.max_price is not None:
        filtered = [c for c in filtered if c["final_price"] <= intent.max_price]
    if intent.min_price is not None:
        filtered = [c for c in filtered if c["final_price"] >= intent.min_price]
    if intent.difficulty:
        difficulty_keywords = {
            "easy": ["новичок", "начинающий", "базовый", "с нуля", "легкий", "入门"],
            "hard": ["продвинутый", "эксперт", "сложный", "профессиональный", "углубленный"]
        }
        keywords = difficulty_keywords.get(intent.difficulty, [])
        if keywords:
            filtered = [c for c in filtered if any(kw in c["name"].lower() or kw in c["description"].lower() for kw in keywords)]
    return filtered


def extract_intent(user_message: str, median_price: float) -> Intent:
    # Динамический лимит для "подешевле" – 70% от медианы
    cheap_limit = int(median_price * 0.7) if median_price else 20000

    system_prompt = f"""
Ты — анализатор намерений. Из сообщения пользователя извлеки параметры для фильтрации курсов.
Верни ТОЛЬКО JSON (без пояснений, без markdown) в формате:
{{"topic": string|null, "max_price": number|null, "min_price": number|null, "difficulty": "easy"|"hard"|null}}

Правила:
- topic: тема курса ('акции', 'облигации', 'портфель', 'инвестиции', 'криптовалюты', 'децентрализованные финансы', 'DeFi').
- max_price: максимальная цена в рублях.
   * Если пользователь просит 'подешевле', 'дешёвые', 'эконом' без суммы, установи max_price = {cheap_limit}.
   * Если явно сказано 'до X', 'не дороже X' — ставь X.
- min_price: минимальная цена ('от X', 'дороже X').
- difficulty: 'easy' для 'новичок','начинающий','легкий','базовый'; 'hard' для 'продвинутый','сложный','эксперт'.

Примеры:
Пользователь: "подешевле" → {{"topic": null, "max_price": {cheap_limit}, "min_price": null, "difficulty": null}}
Пользователь: "курсы по акциям до 30000" → {{"topic": "акции", "max_price": 30000, "min_price": null, "difficulty": null}}
Пользователь: "что-то для новичков не дороже 15000" → {{"topic": null, "max_price": 15000, "min_price": null, "difficulty": "easy"}}

Сообщение пользователя:
"""
    try:
        response = client.chat.completions.create(
            model="google/gemini-2.5-flash-lite",
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_message}
            ],
            temperature=0,  # для извлечения intent лучше 0
        )
        content = response.choices[0].message.content.strip()
        # Очистка от возможных markdown-тегов
        if content.startswith("```json"):
            content = content[7:]
        if content.endswith("```"):
            content = content[:-3]
        data = json.loads(content)
        logger.info(f"Intent extracted: {data}")  # ← добавлено логирование
        return Intent(
            topic=data.get("topic"),
            max_price=float(data["max_price"]) if data.get("max_price") is not None else None,
            min_price=float(data["min_price"]) if data.get("min_price") is not None else None,
            difficulty=data.get("difficulty")
        )
    except Exception as e:
        logger.warning(f"Ошибка извлечения intent: {e}")  # ← уровень warning
        return Intent()




def generate_assistant_response(user_id: int, user_message: str, recommended_courses: List[Dict],
                                fallback_courses: List[Dict]) -> str:
    history = context_store.get(user_id, [])
    no_results = (len(recommended_courses) == 0)

    courses_for_prompt = recommended_courses if recommended_courses else fallback_courses
    courses_text = "\n".join(
        [f"- {c['name']} (цена: {c['final_price']:.2f} руб., релевантность: {c['probability']}%)" for c in
         courses_for_prompt])
    if no_results:
        extra_instruction = "По вашему запросу не найдено подходящих курсов. Вот самые популярные курсы (топ-10) — возможно, они вас заинтересуют."
    else:
        extra_instruction = "Вот курсы, подходящие под ваш запрос (отсортированы по релевантности)."

    system_prompt = (
        "Ты — дружелюбный ассистент по подбору курсов.\n"
        f"{extra_instruction}\n\n"
        f"Список курсов:\n{courses_text}\n\n"
        "Отвечай на русском, кратко, предлагай эти курсы. Учитывай историю диалога. Не выдумывай курсы, которых нет в списке."
    )
    messages = [{"role": "system", "content": system_prompt}]
    last_history = history[-5:] if len(history) > 5 else history
    messages.extend(last_history)
    try:
        response = client.chat.completions.create(
            model="google/gemini-2.5-flash-lite",
            messages=messages,
            temperature=0.7,
            max_tokens=600
        )
        return response.choices[0].message.content
    except Exception as e:
        logger.error(f"Ошибка генерации ответа: {e}")
        fallback_reply = "Извините, произошла техническая ошибка. Вот рекомендованные курсы:\n"
        for c in courses_for_prompt:
            fallback_reply += f"- {c['name']} – {c['final_price']:.2f} руб.\n"
        return fallback_reply


# ---------- Эндпоинты ----------

from fastapi.staticfiles import StaticFiles
app.mount("/static", StaticFiles(directory="static"), name="static")

@app.get("/")
async def get_index():
    return FileResponse("static/index.html")


@app.post("/start")
async def start_dialog(user_id: int = Query(...)):
    if user_id not in user_data:
        raise HTTPException(status_code=404, detail="Пользователь не найден")
    context_store[user_id] = []
    top_courses = get_top_courses(user_data[user_id], 3)
    greeting = "Привет! Я помогу подобрать курсы.\n"
    if top_courses:
        greeting += "Вот топ-3 курса, рекомендованных для вас:\n"
        for idx, c in enumerate(top_courses, 1):
            greeting += f"{idx}. {c['name']} – {c['final_price']:.2f} руб.\n"
    else:
        greeting += "К сожалению, для вас пока нет курсов."
    context_store[user_id].append({"role": "assistant", "content": greeting})
    return {"reply": greeting}


@app.post("/chat", response_model=ChatResponse)
async def chat(request: ChatRequest):
    user_id = request.user_id
    user_text = request.text.strip()
    if not user_text:
        raise HTTPException(status_code=400, detail="Текст не может быть пустым")
    if user_id not in user_data:
        raise HTTPException(status_code=404, detail="Пользователь не найден")
    if user_id not in context_store:
        raise HTTPException(status_code=400, detail="Диалог не инициализирован. Вызовите /start")

    context_store[user_id].append({"role": "user", "content": user_text})

    all_courses = user_data[user_id]
    # Вычисляем медианную цену всех курсов пользователя
    prices = [c["final_price"] for c in all_courses]
    median_price = median(prices) if prices else 10000
    intent = extract_intent(user_text, median_price)  # передаём медиану

    filtered = filter_courses_by_intent(all_courses, intent)
    recommended = sorted(filtered, key=lambda x: x["probability"], reverse=True) if filtered else []
    fallback = get_top_courses(all_courses, 3)

    assistant_reply = generate_assistant_response(user_id, user_text, recommended, fallback)
    context_store[user_id].append({"role": "assistant", "content": assistant_reply})

    recommendations_to_show = recommended if recommended else fallback
    return ChatResponse(reply=assistant_reply, recommendations=recommendations_to_show[:3])


@app.get("/history/{user_id}")
async def get_history(user_id: int):
    if user_id not in context_store:
        raise HTTPException(status_code=404, detail="История не найдена")
    return {"history": context_store[user_id]}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8000)