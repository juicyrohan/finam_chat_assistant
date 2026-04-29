# preprocessing.py
import re
from difflib import get_close_matches

# Словарь известных тем и команд (можно вынести из main.py)
KNOWN_TOPICS = ["криптовалюта", "крипта", "недвижимость", "акции", "облигации", "фьючерсы", "децентрализованные финансы", "defi", "жильё"]
COMMANDS = ["сбрось фильтры", "сбрось", "неважно по цене", "подешевле", "ещё дешевле", "самый дорогой", "самый дешёвый"]

def extract_price(text: str) -> float | None:
    """Извлекает цену из текста с помощью регулярных выражений."""
    patterns = [
        r'(?:дешевле|не дороже|до|менее|меньше)\s*(\d+(?:[.,]\d+)?)',
        r'(\d+(?:[.,]\d+)?)\s*(?:руб|р\.|рублей)',
        r'(\d+(?:[.,]\d+)?)\s*руб',
    ]
    for pat in patterns:
        match = re.search(pat, text, re.IGNORECASE)
        if match:
            try:
                return float(match.group(1).replace(',', '.'))
            except ValueError:
                continue
    return None

def fix_typos(text: str) -> str:
    """Исправляет опечатки в ключевых словах (темы, команды)."""
    words = text.split()
    corrected_words = []
    for word in words:
        # Сначала проверяем, не является ли слово командой
        if word in COMMANDS:
            corrected_words.append(word)
            continue
        # Ищем близкое слово среди известных тем
        match = get_close_matches(word.lower(), KNOWN_TOPICS, n=1, cutoff=0.8)
        if match:
            corrected_words.append(match[0])
        else:
            corrected_words.append(word)
    return " ".join(corrected_words)

def is_empty_message(text: str) -> bool:
    """Проверяет, не является ли сообщение пустым или состоящим из эмодзи/стоп-слов."""
    # Упрощённая версия
    if not text or len(text.strip()) < 2:
        return True
    # Можно добавить проверку на одни эмодзи/знаки препинания
    import string
    if all(ch in string.punctuation or ch.isspace() for ch in text):
        return True
    return False