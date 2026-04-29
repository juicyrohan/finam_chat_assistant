import os
import csv
import json
import logging
from typing import Dict, List, Optional, Any
from contextlib import asynccontextmanager

import httpx

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel
from openai import OpenAI

# В начале main.py, после импортов
QUICK_RESPONSES = {
    r"^(привет|здравствуйте|добрый день|hello)$": "Здравствуйте! Чем могу помочь?",
    r"^(спасибо|благодарю|thanks)$": "Пожалуйста! Обращайтесь.",
    r"^(пока|до свидания|bye)$": "До свидания! Всего доброго.",
    r"^(что ты умеешь|как тебя зовут|кто ты)$": "Я ассистент по подбору курсов. Могу помочь найти курс по теме или цене."
}

def quick_guardrail(text: str) -> str | None:
    """Если сообщение соответствует известным паттернам, возвращает ответ. Иначе None."""
    import re
    text_lower = text.lower().strip()
    for pattern, response in QUICK_RESPONSES.items():
        if re.match(pattern, text_lower):
            return response
    return None

# Синонимы для тем (регистронезависимый поиск)
TOPIC_SYNONYMS = {
    "крипта": ["криптовалют", "крипто", "биткоин", "эфир", "цифровые валюты", "defi", "децентрализованные финансы"],
    "недвижимость": ["недвижка", "жильё", "квартира", "дом", "недвижим"],
    "акции": ["акция", "equity", "фондовый рынок", "ценные бумаги", "торговля акциями"],
    "облигации": ["облигация", "бонд", "долговой рынок", "надёжный доход"],
    "инвестиции": ["инвестирование", "портфель", "вложения", "капитал"],
    "фьючерсы": ["фьючерс", "фьюч", "дериватив", "опционы", "производные"],   # новая строка
}

# Нормализация тем (синонимы -> каноническое название)
CANONICAL_TOPICS = {
    "крипта": "криптовалюты",
    "криптовалюты": "криптовалюты",
    "defi": "криптовалюты",
    "децентрализованные финансы": "криптовалюты",
    "недвижка": "недвижимость",
    "жильё": "недвижимость",
    "недвижимость": "недвижимость",
    "фьюч": "фьючерсы",
    "фьючерсы": "фьючерсы",
    "акции": "акции",
    "облигации": "облигации",
}

# ---------- Конфигурация ----------
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

DATA_PATH = os.getenv("DATA_PATH", "./data/df.csv")  # для запуска скрипта поменять на /data/df.csv
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY")
LLM_BASE_URL = os.getenv("LLM_BASE_URL")
LLM_MODEL = os.getenv("LLM_MODEL")

if not OPENROUTER_API_KEY:
    raise ValueError("Не задана переменная окружения OPENROUTER_API_KEY")

# ---------- Настройка HTTP-клиента для корпоративной сети (прокси + отключение SSL) ----------

http_client = httpx.Client(verify=False)

client = OpenAI(
    base_url=LLM_BASE_URL,
    api_key=OPENROUTER_API_KEY,
    http_client=http_client,
    default_headers={
        "HTTP-Referer": "http://localhost:8000",
        "X-OpenRouter-Title": "Finam Course Assistant"
    }
)


# Глобальные структуры
user_data: Dict[int, List[Dict]] = {}
context_store: Dict[int, Dict] = {}  # {user_id: {"messages": list, "intent": dict}}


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
                        "final_price": price * (1 - discount / 100),
                        "discount": discount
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

def filter_courses_by_intent(courses: List[Dict], intent: dict) -> List[Dict]:
    filtered = courses[:]
    if intent.get("topic"):
        topic_lower = intent["topic"].lower()
        keywords = [topic_lower] + TOPIC_SYNONYMS.get(topic_lower, [])
        filtered = [
            c for c in filtered
            if any(kw in c["name"].lower() or kw in c["description"].lower() for kw in keywords)
        ]
    # Если ignore_price = true, не применяем ценовые фильтры
    if not intent.get("ignore_price"):
        if intent.get("max_price") is not None:
            filtered = [c for c in filtered if c["final_price"] <= intent["max_price"]]
        if intent.get("min_price") is not None:
            filtered = [c for c in filtered if c["final_price"] >= intent["min_price"]]
    return filtered


def score_course_by_rank(course: dict, intent: dict, filtered_courses: list) -> float:
    """
    Ранжирование по порядку (рангам) внутри отфильтрованного списка.
    Чем меньше ранг (1 = лучший), тем выше итоговый скор (преобразуем в обратную величину).
    """
    if not filtered_courses:
        return 0.0

    # Сортируем курсы по probability, цене, скидке отдельно
    sorted_by_prob = sorted(filtered_courses, key=lambda x: x["probability"], reverse=True)
    sorted_by_price = sorted(filtered_courses, key=lambda x: x["final_price"])
    sorted_by_discount = sorted(filtered_courses, key=lambda x: x.get("discount", 0), reverse=True)

    # Находим ранг текущего курса в каждой сортировке (1-based)
    rank_prob = sorted_by_prob.index(course) + 1
    rank_price = sorted_by_price.index(course) + 1
    rank_discount = sorted_by_discount.index(course) + 1

    N = len(filtered_courses)
    # Преобразуем ранг в "балл" от 1 (лучший) до 0 (худший)
    score_prob = 1 - (rank_prob - 1) / N
    score_price = 1 - (rank_price - 1) / N  # чем дешевле, тем выше балл
    score_discount = 1 - (rank_discount - 1) / N

    w_prob = 0.5
    w_price = 0.3
    w_discount = 0.2
    if intent.get("max_price") is not None:
        w_price = 0.6
        w_prob = 0.2
        w_discount = 0.2

    return w_prob * score_prob + w_price * score_price + w_discount * score_discount

def calculate_median_price(courses: List[Dict]) -> float:
    """Вычисляет медианную цену курсов пользователя (final_price)."""
    prices = [c["final_price"] for c in courses]
    if not prices:
        return 5000.0  # значение по умолчанию
    sorted_prices = sorted(prices)
    n = len(sorted_prices)
    if n % 2 == 0:
        return (sorted_prices[n // 2 - 1] + sorted_prices[n // 2]) / 2
    else:
        return sorted_prices[n // 2]



def update_intent_context(current_intent: dict, new_intent: dict, user_courses: list) -> dict:
    """Обновляет текущий intent на основе нового извлечённого."""
    updated = current_intent.copy()

    # 1. Обновление topic (замена, если указан)
    if new_intent.get("topic") is not None:
        raw_topic = new_intent["topic"]
        updated["topic"] = CANONICAL_TOPICS.get(raw_topic, raw_topic)

    # 2. Обновление min_price (только увеличение)
    if new_intent.get("min_price") is not None:
        old_min = updated.get("min_price", 0)
        updated["min_price"] = max(old_min, new_intent["min_price"])

    # 3. Обработка max_price и relative_price_reduction
    if new_intent.get("relative_price_reduction"):
        # Пользователь сказал "подешевле" без цифры
        if updated.get("max_price") is None:
            median_price = calculate_median_price(user_courses)
            updated["max_price"] = median_price * 0.7
            updated["last_reduction_step"] = 0.7
        else:
            # Уменьшаем текущий max_price на 20% (коэффициент 0.8)
            updated["max_price"] = updated["max_price"] * 0.8
            if updated["max_price"] < 100:
                updated["max_price"] = 100
            updated["last_reduction_step"] = updated.get("last_reduction_step", 0.7) * 0.8
    elif new_intent.get("max_price") is not None:
        # Абсолютное значение
        if updated.get("max_price") is None:
            updated["max_price"] = new_intent["max_price"]
        else:
            updated["max_price"] = min(updated["max_price"], new_intent["max_price"])
        updated["last_reduction_step"] = None

    # 4. Сброс фильтров
    if new_intent.get("reset_filters"):
        updated = {"topic": None, "max_price": None, "min_price": None, "last_reduction_step": None}

    # Сброс только цены (сохраняем тему)
    if new_intent.get("reset_price"):
        updated["max_price"] = None
        updated["min_price"] = None
        updated["last_reduction_step"] = None

    # Временный флаг ignore_price (не сохраняется в постоянный intent, только для текущего запроса)
    if new_intent.get("ignore_price"):
        updated["ignore_price"] = True
    else:
        updated.pop("ignore_price", None)  # удаляем, если был

    return updated

def extract_intent(user_message: str) -> dict:
    """Извлекает intent из сообщения (без difficulty)."""
    system_prompt = """
    Ты — анализатор намерений. Из сообщения пользователя извлеки параметры для фильтрации курсов. Верни ТОЛЬКО JSON в формате:
    {
      "topic": string|null,
      "max_price": number|null,
      "min_price": number|null,
      "relative_price_reduction": boolean,
      "reset_filters": boolean,
      "reset_price": boolean,
      "ignore_price": boolean
    }

    Правила:
    - relative_price_reduction = true, если пользователь просит "подешевле", "дешевле", "снизь цену", "ещё дешевле" БЕЗ указания суммы.
    - max_price = число, если называет цену ("дешевле 2000", "не дороже 1500").
    - min_price = число, если "дороже 1000", "от 500".
    - reset_filters = true, если "сбрось", "забудь про цену", "покажи все курсы" (сбрасывает всё). Также если пользователь отвечает "да", "ага", "конечно" на предложение сбросить фильтры (контекст берётся из предыдущего сообщения ассистента).
    - reset_price = true, если "неважно по цене", "любая цена", "игнорируй цену", "без ограничения по цене" (сбрасывает только max/min price, тему оставляет).
    - ignore_price = true, если пользователь спрашивает "самый дорогой", "самый дешёвый", "максимальная цена", "какой курс дороже всех", "какой самый дорогой" и т.п. (временно игнорировать ценовой фильтр для ответа на этот вопрос).

    Примеры:
    "хочу курс по акциям" → {"topic": "акции", "max_price": null, "min_price": null, "relative_price_reduction": false, "reset_filters": false, "reset_price": false, "ignore_price": false}
    "подешевле" → {"topic": null, "max_price": null, "min_price": null, "relative_price_reduction": true, "reset_filters": false, "reset_price": false, "ignore_price": false}
    "ещё дешевле" → {"topic": null, "max_price": null, "min_price": null, "relative_price_reduction": true, "reset_filters": false, "reset_price": false, "ignore_price": false}
    "дешевле 3000" → {"topic": null, "max_price": 3000, "min_price": null, "relative_price_reduction": false, "reset_filters": false, "reset_price": false, "ignore_price": false}
    "сбрось фильтры" → {"topic": null, "max_price": null, "min_price": null, "relative_price_reduction": false, "reset_filters": true, "reset_price": false, "ignore_price": false}
    "неважно по цене" → {"topic": null, "max_price": null, "min_price": null, "relative_price_reduction": false, "reset_filters": false, "reset_price": true, "ignore_price": false}
    "самый дорогой курс" → {"topic": null, "max_price": null, "min_price": null, "relative_price_reduction": false, "reset_filters": false, "reset_price": false, "ignore_price": true}
    "какой самый дешёвый" → {"topic": null, "max_price": null, "min_price": null, "relative_price_reduction": false, "reset_filters": false, "reset_price": false, "ignore_price": true}
    """
    try:
        response = client.chat.completions.create(
            model=LLM_MODEL,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_message}
            ],
            temperature=0,
        )
        content = response.choices[0].message.content.strip()
        # Очистка от markdown
        if content.startswith("```json"):
            content = content[7:]
        if content.endswith("```"):
            content = content[:-3]
        data = json.loads(content)
        logger.info(f"Intent extracted: {data}")
        return data
    except Exception as e:
        logger.warning(f"Ошибка извлечения intent: {e}")
        return  {
            "topic": None,
            "max_price": None,
            "min_price": None,
            "relative_price_reduction": False,
            "reset_filters": False,
            "reset_price": False,
            "ignore_price": False
        }

def validate_reply_against_courses(reply: str, recommended_courses: List[Dict]) -> str:
    """Если в ответе упоминается курс, которого нет в списке recommended, удаляем упоминание."""
    # Простейший алгоритм: найти в reply названия курсов из recommended
    # Если название не найдено – убираем всю строку или заменяем на fallback.
    # Для простоты можно просто проверить, что все курсы, упомянутые в формате "Курс X", присутствуют в списке.
    # course_names = [c["name"].lower() for c in recommended_courses]
    # lines = reply.split('\n')
    # validated_lines = []
    # for line in lines:
    #     # Ищем слово "курс" или "—" и проверяем, есть ли упомянутое имя
    #     # Это очень упрощённо. Лучше использовать re для поиска паттернов.
    #     # Если сомневаетесь – пропустите этот шаг или замените на более надёжный подход.
    #     validated_lines.append(line)
    # В текущей версии можно просто вернуть reply, не меняя.
    return reply

def generate_assistant_response(user_id: int, user_message: str, recommended_courses: List[Dict],
                                current_intent: dict, ignore_price: bool = False) -> tuple[str, bool]:
    """
    Возвращает (текст_ответа, show_recommendations)
    """
    history = context_store[user_id]["messages"]
    no_results = (len(recommended_courses) == 0)
    # Формируем строку с активными фильтрами
    filters_text = ""
    if current_intent.get("topic"):
        filters_text += f"Тема: {current_intent['topic']}. "
    if current_intent.get("max_price") is not None:
        filters_text += f"Цена не выше {current_intent['max_price']:.0f} руб. "
    if current_intent.get("min_price") is not None:
        filters_text += f"Цена не ниже {current_intent['min_price']:.0f} руб. "
    if not filters_text:
        filters_text = "Активных фильтров нет."
    if ignore_price or current_intent.get("ignore_price"):
        filters_text += " (Временно игнорируем цену, так как вы спросили о крайних значениях). "

    # Базовый системный промпт (общий для обоих случаев)
    base_prompt = (
        "Ты — дружелюбный ассистент по подбору курсов.\n"
        f"Активные фильтры: {filters_text}\n\n"
        "Верни ответ строго в формате JSON:\n"
        '{"reply": "текст ответа", "show_recommendations": boolean}\n\n'
        "Правила для show_recommendations:\n"
        "- true, если пользователь явно или по контексту запрашивает подбор курсов (например, 'хочу курс', 'покажи', 'подбери', 'что есть по...', 'посоветуй', уточняет цену/тему, спрашивает 'что ещё?', 'а есть ещё варианты?').\n"
        "- false, если пользователь здоровается, благодарит, спрашивает 'как дела?', 'что ты умеешь?', просит подробнее рассказать о конкретном курсе без запроса других.\n\n"
        "Примеры:\n"
        'Пользователь: "привет" → {"reply": "Здравствуйте! Чем могу помочь?", "show_recommendations": false}\n'
        'Пользователь: "хочу курс по акциям" → {"reply": "Вот курсы по акциям из вашей подборки:", "show_recommendations": true}\n'
        'Пользователь: "подешевле" → {"reply": "Хорошо, вот курсы дешевле:", "show_recommendations": true}\n'
        'Пользователь: "спасибо" → {"reply": "Пожалуйста! Обращайтесь.", "show_recommendations": false}\n'
    )

    if no_results:
        system_prompt = base_prompt + (
            "\nПо вашему запросу ничего не найдено. Предложи пользователю сбросить фильтры или изменить запрос.\n"
            "Не выдумывай курсы. Отвечай вежливо на русском, кратко.\n"
            "Пример ответа: {\"reply\": \"К сожалению, ничего не найдено. Попробуйте сбросить фильтры.\", \"show_recommendations\": false}"
        )
    else:
        courses_text = "\n".join(
            [f"- {c['name']} (цена: {c['final_price']:.2f} руб., релевантность: {c['probability']}%)"
             for c in recommended_courses[:10]]
        )
        system_prompt = base_prompt + (
            "\nТЫ ОБЯЗАН ИСПОЛЬЗОВАТЬ ТОЛЬКО КУРСЫ ИЗ ПРИВЕДЁННОГО НИЖЕ СПИСКА. НЕ ВЫДУМЫВАЙ ДРУГИЕ КУРСЫ.\n"
            "ТЫ НЕ ДОЛЖЕН самостоятельно сбрасывать фильтры.\n"
            f"Список курсов:\n{courses_text}\n"
            "Отвечай на русском, кратко.\n"
            "Пример ответа: {\"reply\": \"Вот подходящие курсы:\", \"show_recommendations\": true}"
        )

    messages = [{"role": "system", "content": system_prompt}]
    last_history = history[-5:] if len(history) > 5 else history
    messages.extend(last_history)
    try:
        response = client.chat.completions.create(
            model=LLM_MODEL,
            messages=messages,
            temperature=0.7,
            max_tokens=500
        )
        content = response.choices[0].message.content.strip()
        logger.info(f"Raw LLM response: {content[:200]}...")

        # Очистка от markdown
        if content.startswith("```json"):
            content = content[7:]
        if content.endswith("```"):
            content = content[:-3]
        content = content.strip()

        # Поиск JSON в ответе (на случай, если LLM добавила пояснения)
        import re
        json_match = re.search(r'\{.*\}', content, re.DOTALL)
        if json_match:
            content = json_match.group(0)

        data = json.loads(content)
        reply = data.get("reply", "Извините, не удалось сформировать ответ.")
        reply = validate_reply_against_courses(reply, recommended_courses)
        show_recs = data.get("show_recommendations", False)
        logger.info(f"Generated reply (show_recs={show_recs}): {reply[:100]}...")
        return reply, show_recs
    except Exception as e:
        logger.error(f"Ошибка генерации ответа: {e}")
        if no_results:
            return "Извините, произошла ошибка. Попробуйте сбросить фильтры командой 'сбрось фильтры'.", False
        else:
            fallback_reply = "Извините, произошла техническая ошибка. Вот рекомендованные курсы:\n"
            for c in recommended_courses[:5]:
                fallback_reply += f"- {c['name']} – {c['final_price']:.2f} руб.\n"
            return fallback_reply, True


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

    # Инициализация структуры диалога
    context_store[user_id] = {
        "messages": [],
        "intent": {
            "topic": None,
            "max_price": None,
            "min_price": None,
            "last_reduction_step": None
        }
    }

    # Топ‑3 курса по probability
    top_courses = get_top_courses(user_data[user_id], 3)

    # Текстовое приветствие
    if top_courses:
        greeting = "Привет! Я помогу подобрать курсы.\nВот топ-3 курса, рекомендованных для вас:"
    else:
        greeting = "Привет! Я помогу подобрать курсы.\nК сожалению, для вас пока нет курсов."

    # Сохраняем сообщение ассистента в историю
    context_store[user_id]["messages"].append({"role": "assistant", "content": greeting})

    # Возвращаем и текст, и список рекомендаций для отображения карточек
    return {
        "reply": greeting,
        "recommendations": top_courses
    }

@app.post("/chat", response_model=ChatResponse)
async def chat(request: ChatRequest):
    user_id = request.user_id
    user_text = request.text.strip()
    # Проверяем, не спрашивает ли пользователь о крайних значениях (игнорируем цену)
    ignore_price_keywords = ["самый дорогой", "самая дорогая", "максимальная цена", "дороже всего",
                             "самый дешёвый", "самая дешёвая", "минимальная цена", "дешевле всего"]
    # ужна ли здесь лемматизцаия user_text
    ignore_price = any(kw in user_text.lower() for kw in ignore_price_keywords)

    if not user_text:
        raise HTTPException(status_code=400, detail="Текст не может быть пустым")
    if user_id not in user_data:
        raise HTTPException(status_code=404, detail="Пользователь не найден")
    if user_id not in context_store:
        raise HTTPException(status_code=400, detail="Диалог не инициализирован. Вызовите /start")

        # 2. Preprocessing
    import preprocessing as pp
    if pp.is_empty_message(user_text):
        return ChatResponse(reply="Извините, я не понял. Можете переформулировать?", recommendations=[])

    corrected_text = pp.fix_typos(user_text)
    extracted_price = pp.extract_price(corrected_text)

    # 3. Quick guardrail
    quick_reply = quick_guardrail(corrected_text)
    if quick_reply:
        # Добавляем сообщение в историю (чтобы диалог выглядел цельным)
        context_store[user_id]["messages"].append({"role": "user", "content": user_text})
        context_store[user_id]["messages"].append({"role": "assistant", "content": quick_reply})
        return ChatResponse(reply=quick_reply, recommendations=[])

    # 1. Добавляем сообщение пользователя в историю
    context_store[user_id]["messages"].append({"role": "user", "content": user_text})

    # 2. Извлекаем новый intent из сообщения
    new_intent = extract_intent(user_text)

    # 3. Обновляем накопленный intent пользователя
    current_intent = context_store[user_id].get("intent", {})
    all_courses = user_data[user_id]
    updated_intent = update_intent_context(current_intent, new_intent, all_courses)
    if updated_intent.get("ignore_price"):
        logger.info(f"Ignoring price filters for this request (user {user_id})")
    context_store[user_id]["intent"] = updated_intent
    logger.info(f"Updated intent for user {user_id}: {updated_intent}")

    # 4. Фильтруем курсы по текущему intent
    if ignore_price:
        # Временно игнорируем цену (для вопросов о крайних значениях)
        temp_intent = updated_intent.copy()
        temp_intent["max_price"] = None
        temp_intent["min_price"] = None
        filtered = filter_courses_by_intent(all_courses, temp_intent)
        logger.info(f"Ignoring price filters for user {user_id} (extreme value query)")
    else:
        filtered = filter_courses_by_intent(all_courses, updated_intent)

    if filtered:
        scored = [(c, score_course_by_rank(c, updated_intent, filtered)) for c in filtered]
        scored.sort(key=lambda x: x[1], reverse=True)
        recommended = [c for c, _ in scored]
    else:
        recommended = []   # Нет подходящих курсов – не подсовываем fallback

    logger.info(f"Filtered {len(filtered)} courses, recommended {len(recommended)} courses")
    # а зечем мы всегда генерируем ответ если мы можем просто показать курсы - это ведь излишне - как будто надо генерировать ответ в том случае когда мы не уверены и хотим уточнить у пользотваеля чего он хочет
    assistant_reply, show_recs = generate_assistant_response(
        user_id, user_text, recommended, updated_intent, ignore_price
    )
    context_store[user_id]["messages"].append({"role": "assistant", "content": assistant_reply})

    # 8. Формируем рекомендации для фронтенда (только если show_recs == True)
    if show_recs:
        # Показываем топ-3 из отфильтрованных, если есть, иначе топ-3 по probability
        if recommended:
            recommendations_to_show = recommended[:3]
        else:
            recommendations_to_show = get_top_courses(all_courses, 3)
    else:
        recommendations_to_show = []

    return ChatResponse(reply=assistant_reply, recommendations=recommendations_to_show)


@app.get("/history/{user_id}")
async def get_history(user_id: int):
    if user_id not in context_store:
        raise HTTPException(status_code=404, detail="История не найдена")
    return {"history": context_store[user_id]["messages"], "intent": context_store[user_id]["intent"]}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8000)