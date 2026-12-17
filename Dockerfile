FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DOGGOCATION_HOST=0.0.0.0 \
    DOGGOCATION_PORT=8080

WORKDIR /app

RUN adduser --disabled-password --gecos "" appuser

COPY pyproject.toml README.md LICENSE ./
COPY doggocation_planner ./doggocation_planner

RUN pip install --no-cache-dir ".[cloud]" && \
    mkdir -p /app/var/outbox && \
    chown -R appuser:appuser /app

USER appuser

EXPOSE 8080

CMD ["uvicorn", "doggocation_planner.web.server:app", "--host", "0.0.0.0", "--port", "8080"]
