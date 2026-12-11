FROM python:3.12.16-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64
# Correctifs Debian publiés après la base épinglée (CVE-2026-53613 util-linux, CVE-2026-136270 glibc) ; à retirer quand la base les contient.
RUN apt-get update \
    && apt-get install -y --no-install-recommends --only-upgrade libc6 libc-bin bsdutils libblkid1 libmount1 libsmartcols1 libuuid1 mount util-linux util-linux-extra \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH="/app/.venv/bin:$PATH"
WORKDIR /app

RUN pip install --no-cache-dir uv==0.13.8 \
    && useradd --uid 10001 --user-group --create-home market

COPY pyproject.toml uv.lock ./
COPY libs/ libs/
COPY services/auth/pyproject.toml services/auth/
COPY services/catalog/pyproject.toml services/catalog/
COPY services/order/pyproject.toml services/order/
COPY services/inventory/pyproject.toml services/inventory/
COPY services/payment/pyproject.toml services/payment/
COPY services/delivery/pyproject.toml services/delivery/
COPY services/dashboard_api/pyproject.toml services/dashboard_api/
COPY simulator/pyproject.toml simulator/
COPY data/spark_jobs/streaming/pyproject.toml data/spark_jobs/streaming/
COPY data/spark_jobs/batch/pyproject.toml data/spark_jobs/batch/pyproject.toml
RUN uv sync --frozen --package market-auth --no-install-workspace

COPY services/auth/ services/auth/
RUN uv sync --frozen --package market-auth

ENV HOME=/home/market

# L'entrypoint copie les secrets 0600 puis remplace root par l'utilisateur applicatif.
ENTRYPOINT ["/bin/sh", "/app/services/auth/entrypoint.sh"]
