# syntax=docker/dockerfile:1
FROM python:3.12.10-slim

# Установка системных зависимостей, если требуется (например, для pandas)
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    && rm -rf /var/lib/apt/lists/*

# Создание непривилегированного пользователя
RUN groupadd -r appuser && useradd -r -g appuser appuser

# Рабочая директория
WORKDIR /app

# Копирование и установка Python-зависимостей
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Копирование исходного кода и статики
COPY main.py .
COPY static/ ./static/

# Создание директории для данных и назначение прав пользователю appuser
RUN mkdir /data && chown -R appuser:appuser /app /data

# Переключение на непривилегированного пользователя
USER appuser

# Переменные окружения
ENV DATA_PATH=/data/df.csv

# Запуск Uvicorn
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]