FROM python:3.12-slim
WORKDIR /srv
RUN --mount=type=secret,id=pip_ca \
    if [ -r /run/secrets/pip_ca ]; then export PIP_CERT=/run/secrets/pip_ca; fi && \
    pip install --no-cache-dir fastapi==0.115.12 asyncpg==0.30.0 uvicorn==0.34.2 httpx==0.28.1
COPY app app
CMD ["uvicorn","app.main:app","--host","0.0.0.0","--port","8000"]
