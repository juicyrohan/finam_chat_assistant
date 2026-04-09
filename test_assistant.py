import requests
import pytest

BASE_URL = "http://localhost:8000"

# ---------- Вспомогательные функции ----------
def start_dialog(session, user_id: int):
    resp = session.post(f"{BASE_URL}/start", params={"user_id": user_id})
    assert resp.status_code == 200
    return resp.json()

def send_message(session, user_id: int, text: str):
    resp = session.post(f"{BASE_URL}/chat", json={"user_id": user_id, "text": text})
    assert resp.status_code == 200
    return resp.json()

def get_history(session, user_id: int):
    resp = session.get(f"{BASE_URL}/history/{user_id}")
    assert resp.status_code == 200
    return resp.json()

@pytest.fixture
def session():
    with requests.Session() as sess:
        yield sess

# ---------- Тесты ----------
def test_scenario1_crypto_price_reduction_reset(session):
    """Сценарий 1: крипта → подешевле → ещё дешевле → сброс фильтров (User 1)"""
    user_id = 1
    start_dialog(session, user_id)

    # 1. Курс по крипте
    send_message(session, user_id, "курс по крипте")
    hist = get_history(session, user_id)
    assert hist["intent"].get("topic") in ["криптовалюты", "крипта"]
    assert hist["intent"].get("max_price") is None

    # 2. Подешевле
    resp = send_message(session, user_id, "подешевле")
    hist = get_history(session, user_id)
    max_price1 = hist["intent"]["max_price"]
    assert max_price1 is not None and max_price1 > 0
    assert len(resp.get("recommendations", [])) == 0
    # Проверяем, что в ответе есть сообщение об отсутствии (любыми словами)
    assert any(phrase in resp["reply"].lower() for phrase in ["не найдено", "ничего", "нет курсов"])

    # 3. Ещё дешевле
    resp = send_message(session, user_id, "ещё дешевле")
    hist = get_history(session, user_id)
    max_price2 = hist["intent"]["max_price"]
    assert max_price2 < max_price1
    assert len(resp.get("recommendations", [])) == 0
    assert any(phrase in resp["reply"].lower() for phrase in ["не найдено", "ничего", "нет курсов"])

    # 4. Сброс фильтров
    resp = send_message(session, user_id, "сбрось фильтры")
    hist = get_history(session, user_id)
    assert hist["intent"].get("max_price") is None
    assert hist["intent"].get("topic") is None
    assert len(resp.get("recommendations", [])) >= 3

def test_scenario2_ignore_price_for_most_expensive(session):
    """Сценарий 2: фьючерсы → подешевле → самый дорогой курс (User 1)"""
    user_id = 1
    start_dialog(session, user_id)

    # 1. Фьючерсы
    send_message(session, user_id, "курс по фьючерсам")
    hist = get_history(session, user_id)
    assert hist["intent"]["topic"] == "фьючерсы"

    # 2. Подешевле – устанавливаем max_price
    send_message(session, user_id, "подешевле")
    hist = get_history(session, user_id)
    max_price = hist["intent"]["max_price"]
    assert max_price is not None

    # 3. Спросим про фьючерсы – их быть не должно (дороже)
    resp = send_message(session, user_id, "а фьючерсы есть?")
    assert any(phrase in resp["reply"].lower() for phrase in ["не найдено", "ничего", "нет"])
    assert len(resp.get("recommendations", [])) == 0

    # 4. Самый дорогой курс – должен игнорировать цену
    resp = send_message(session, user_id, "самый дорогой курс")
    # Проверяем, что в ответе упоминается фьючерс или цена 62000
    assert "фьючерс" in resp["reply"].lower() or "62000" in resp["reply"]
    # Должны быть рекомендации
    assert len(resp.get("recommendations", [])) > 0
    hist = get_history(session, user_id)
    # Цена не должна измениться
    assert hist["intent"]["max_price"] == max_price

def test_scenario3_relative_reduction_user2(session):
    """Сценарий 3: фьючерсы → подешевле → ещё дешевле (User 2)"""
    user_id = 2
    start_dialog(session, user_id)

    send_message(session, user_id, "хочу про фьючерсы")
    hist = get_history(session, user_id)
    assert hist["intent"]["topic"] == "фьючерсы"

    send_message(session, user_id, "подешевле")
    hist = get_history(session, user_id)
    max_price1 = hist["intent"]["max_price"]
    assert max_price1 is not None

    send_message(session, user_id, "ещё дешевле")
    hist = get_history(session, user_id)
    max_price2 = hist["intent"]["max_price"]
    assert max_price2 < max_price1

def test_scenario4_reset_price_keep_topic(session):
    """Сценарий 4: подешевле → недвижимость → неважно по цене (User 10)"""
    user_id = 10
    start_dialog(session, user_id)

    # 1. Установим цену
    send_message(session, user_id, "подешевле")
    hist = get_history(session, user_id)
    max_price = hist["intent"]["max_price"]
    assert max_price is not None

    # 2. Спросим недвижимость – может быть курс или нет
    resp = send_message(session, user_id, "а по недвижке есть?")
    hist = get_history(session, user_id)
    assert hist["intent"]["topic"] == "недвижимость"
    assert hist["intent"]["max_price"] == max_price  # цена сохранилась

    # 3. Сбросим цену
    resp = send_message(session, user_id, "неважно по цене")
    hist = get_history(session, user_id)
    assert hist["intent"]["max_price"] is None
    assert hist["intent"]["topic"] == "недвижимость"
    # Проверяем, что в ответе есть упоминание недвижимости
    assert "недвижимост" in resp["reply"].lower() or "недвижк" in resp["reply"].lower()
    # После сброса цены рекомендации должны быть
    assert len(resp.get("recommendations", [])) > 0

def test_scenario5_synonyms(session):
    """Сценарий 5: проверка синонимов (User 1)"""
    user_id = 1
    start_dialog(session, user_id)

    # децентрализованные финансы → криптовалюты (проверяем, что тема нормализована)
    send_message(session, user_id, "децентрализованные финансы")
    hist = get_history(session, user_id)
    assert hist["intent"]["topic"] == "криптовалюты"
    # Проверяем, что в ответе есть криптокурс (не обязательно DeFi)
    resp = send_message(session, user_id, "покажи курсы")
    assert "криптовалют" in resp["reply"].lower() or "defi" in resp["reply"].lower()
    # <-- После явного запроса "покажи курсы" рекомендации должны быть
    assert len(resp.get("recommendations", [])) > 0

    # жильё → недвижимость
    send_message(session, user_id, "жильё")
    hist = get_history(session, user_id)
    assert hist["intent"]["topic"] == "недвижимость"

    # фьюч → фьючерсы
    send_message(session, user_id, "фьюч")
    hist = get_history(session, user_id)
    assert hist["intent"]["topic"] == "фьючерсы"

def test_scenario6_fallback_on_no_results(session):
    """Сценарий 6: запрос 'нефть' находит курс по сырьевым рынкам (User 1)"""
    user_id = 1
    start_dialog(session, user_id)

    resp = send_message(session, user_id, "курс по нефти")
    recommendations = resp.get("recommendations", [])
    # Должен быть найден хотя бы один курс
    assert len(recommendations) > 0
    # Проверяем, что среди названий есть что-то связанное с сырьём или нефтью
    found = any(
        "сырьев" in rec["name"].lower() or "нефт" in rec["name"].lower()
        for rec in recommendations
    )
    assert found, f"Курс по нефти/сырью не найден в рекомендациях: {recommendations}"

def test_scenario7_reset_by_explicit_command(session):
    """Сценарий 7: прямая команда сброса фильтров (User 1)"""
    user_id = 1
    start_dialog(session, user_id)

    send_message(session, user_id, "крипта")
    send_message(session, user_id, "подешевле")
    hist = get_history(session, user_id)
    assert hist["intent"]["max_price"] is not None
    assert hist["intent"]["topic"] is not None

    resp = send_message(session, user_id, "сбрось фильтры")
    hist = get_history(session, user_id)
    assert hist["intent"]["max_price"] is None
    assert hist["intent"]["topic"] is None
    # <-- После сброса должны быть рекомендации (топ-3)
    assert len(resp.get("recommendations", [])) >= 3

def test_scenario8_conditional_recommendations(session):
    """Проверка, что на приветствие карточки НЕ показываются, а на запрос курсов — показываются"""
    user_id = 1
    start_dialog(session, user_id)

    # 1. Просто "привет" – карточек не должно быть
    resp = send_message(session, user_id, "привет")
    assert len(resp.get("recommendations", [])) == 0
    # Проверяем, что ответ содержит приветствие (неважно, "привет" или "здравствуйте")
    assert any(word in resp["reply"].lower() for word in ["привет", "здравствуйте", "добрый"])

    # 2. Запрос курсов – должны быть карточки
    resp = send_message(session, user_id, "хочу курс по крипте")
    assert len(resp.get("recommendations", [])) > 0