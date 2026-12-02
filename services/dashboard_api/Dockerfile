# Contexte de construction : la racine du dépôt (workspace uv).
FROM python:3.12.10-slim

RUN pip install --no-cache-dir --root-user-action=ignore uv==0.13.8

ENV UV_COMPILE_BYTECODE=1 \
    UV_NO_CACHE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:${PATH}"

WORKDIR /app

COPY pyproject.toml uv.lock ./
COPY libs/market_common/pyproject.toml libs/market_common/pyproject.toml
COPY services/auth/pyproject.toml services/auth/pyproject.toml
COPY services/catalog/pyproject.toml services/catalog/pyproject.toml
COPY services/order/pyproject.toml services/order/pyproject.toml
COPY services/inventory/pyproject.toml services/inventory/pyproject.toml
COPY services/payment/pyproject.toml services/payment/pyproject.toml
COPY services/delivery/pyproject.toml services/delivery/pyproject.toml
COPY services/dashboard_api/pyproject.toml services/dashboard_api/pyproject.toml
COPY simulator/pyproject.toml simulator/pyproject.toml
COPY data/spark_jobs/streaming/pyproject.toml data/spark_jobs/streaming/pyproject.toml
COPY data/spark_jobs/batch/pyproject.toml data/spark_jobs/batch/pyproject.toml
RUN uv sync --frozen --package market-dashboard-api --no-dev --no-install-workspace

COPY libs/market_common/market_common libs/market_common/market_common
COPY services/dashboard_api/src services/dashboard_api/src
RUN uv sync --frozen --package market-dashboard-api --no-dev \
    && useradd --system --uid 10001 --create-home --shell /usr/sbin/nologin market

ENV HOME=/home/market
USER market
EXPOSE 8000

HEALTHCHECK --interval=10s --timeout=3s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=2).close()"]

CMD ["uvicorn", "market_dashboard_api.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--no-server-header", "--timeout-graceful-shutdown", "5"]
