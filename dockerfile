# syntax=docker/dockerfile:1
FROM python:3.12.10-slim

# Установка системных зависимостей
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    && rm -rf /var/lib/apt/lists/*

# Создание непривилегированного пользователя
RUN groupadd -r appuser && useradd -r -g appuser appuser

WORKDIR /app

# Копирование и установка зависимостей
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Копирование кода и статики
COPY main.py .
COPY static/ ./static/

# Директория для данных
RUN mkdir /data && chown -R appuser:appuser /app /data

USER appuser

# Переменные окружения по умолчанию
ENV DATA_PATH=/data/df.csv
ENV LLM_MODEL=gpt-4o-mini
ENV LLM_BASE_URL=https://api.openai.com/v1

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]