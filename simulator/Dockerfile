# Outil ponctuel ; contexte de construction : la racine de l'espace de travail.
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
RUN uv sync --frozen --package market-simulator --no-dev --no-install-workspace

COPY libs/market_common/market_common libs/market_common/market_common
COPY simulator simulator
RUN uv sync --frozen --package market-simulator --no-dev \
    && useradd --system --uid 10001 --create-home --shell /usr/sbin/nologin market

ENV HOME=/home/market
USER market
HEALTHCHECK --interval=10s --timeout=3s --retries=3 CMD ["python", "-c", "import market_simulator"]
ENTRYPOINT ["python", "-m", "market_simulator"]
