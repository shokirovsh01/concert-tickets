# Образ только для тестов: приложение, заглушка провайдера и pytest.
FROM python:3.12-slim
WORKDIR /srv
RUN pip install --no-cache-dir fastapi==0.115.12 asyncpg==0.30.0 uvicorn==0.34.2 \
    httpx==0.28.1 pytest==8.3.5
ENV PYTHONPATH=/srv PYTHONDONTWRITEBYTECODE=1
COPY app app
COPY tests/payments tests/payments
