# syntax=docker/dockerfile:1
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PORT=8080

RUN apt-get update && apt-get install -y --no-install-recommends \
        git \
        ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && git config --global --add safe.directory '*' \
    && groupadd --system --gid 65510 dh-no-examiner \
    && useradd --system --uid 65501 --no-create-home --shell /usr/sbin/nologin -G dh-no-examiner dh-candidate \
    && useradd --system --uid 65502 --no-create-home --shell /usr/sbin/nologin -G dh-no-examiner dh-live

WORKDIR /app

COPY pyproject.toml README.md ./
COPY src/ ./src/

RUN pip install --upgrade pip && pip install . \
    && find /app /usr/local/lib/python3.13/site-packages -name 'examiner*.pyc' -delete \
    && chown root:dh-no-examiner /app/src/delivery_harness/examiner.py \
    && chmod 0404 /app/src/delivery_harness/examiner.py \
    && EX_FILE="$(python -B -c 'import delivery_harness.examiner as e; print(e.__file__)')" \
    && chown root:dh-no-examiner "$EX_FILE" \
    && chmod 0404 "$EX_FILE" \
    && test -z "$(find /app /usr/local/lib/python3.13/site-packages -name 'examiner*.pyc')" \
    && python -B -c "import pytest, pytest_asyncio, mcp, fastapi, uvicorn, delivery_harness; print('image runtime deps ok')"

RUN mkdir -p /app/workspace /app/ledger /app/conversations /app/deliveries /app/gate_reports

EXPOSE 8080

# Use exec so SIGTERM reaches uvicorn for clean graceful shutdown
CMD ["sh", "-c", "exec delivery-harness serve --host 0.0.0.0 --port ${PORT:-8080}"]
