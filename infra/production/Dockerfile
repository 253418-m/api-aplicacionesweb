FROM python:3.13-slim-bookworm AS runtime
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1
RUN groupadd --gid 10001 cms && useradd --uid 10001 --gid cms --create-home cms \
    && install -d -o cms -g cms /app /data/cms /data/media /tmp/cms-delivery
WORKDIR /app
COPY infra/production/constraints.txt /constraints.txt

FROM runtime AS core
COPY cms-api/requirements.txt .
RUN pip install -c /constraints.txt -r requirements.txt && pip check
COPY cms-api/app/ app/
COPY cms-api/alembic/ alembic/
COPY cms-api/alembic.ini .
USER cms
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]

FROM runtime AS generator
ARG TARGETARCH
RUN set -eu; \
    case "$TARGETARCH" in \
      amd64) sha=4bdf5a17df300003beb2f8f0e4dfe568e2ca0ff91318220c8537d2655015c430 ;; \
      arm64) sha=ed3f70f63ee12b290ea1e38da08aa7c74c6843f6bed6df828e1e1652ef6d7d98 ;; \
      *) exit 1 ;; \
    esac; \
    apt-get update; \
    apt-get install -y --no-install-recommends ca-certificates curl; \
    curl -fsSL --retry 3 "https://github.com/quarto-dev/quarto-cli/releases/download/v1.10.18/quarto-1.10.18-linux-$TARGETARCH.deb" -o /tmp/quarto.deb; \
    echo "$sha  /tmp/quarto.deb" | sha256sum -c -; \
    apt-get install -y --no-install-recommends /tmp/quarto.deb; \
    rm -rf /var/lib/apt/lists/* /tmp/quarto.deb; \
    test "$(quarto --version)" = 1.10.18
COPY static-sites-generator/requirements.txt .
RUN pip install -c /constraints.txt -r requirements.txt && pip check
COPY static-sites-generator/site_generator/ site_generator/
USER cms
CMD ["python", "-m", "uvicorn", "site_generator.main:create_app", "--factory", "--host", "127.0.0.1", "--port", "8015", "--no-access-log"]

FROM runtime AS review
COPY review-agent/requirements.txt .
RUN pip install -c /constraints.txt -r requirements.txt && pip check
COPY review-agent/review_agent/ review_agent/
USER cms
CMD ["python", "-m", "uvicorn", "review_agent.main:create_app", "--factory", "--host", "127.0.0.1", "--port", "8011", "--no-access-log"]

FROM runtime AS preview
COPY live-preview/requirements.txt .
RUN sed -i 's/uvicorn\[standard\]/uvicorn/' requirements.txt \
    && pip install -c /constraints.txt -r requirements.txt websockets && pip check
COPY live-preview/preview_service/ preview_service/
USER cms
CMD ["python", "-m", "uvicorn", "preview_service.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8012", "--ws", "websockets", "--ws-max-size", "65536", "--no-access-log"]

FROM runtime AS metrics
COPY metrics-navigation/requirements.txt .
RUN pip install -c /constraints.txt -r requirements.txt && pip check
COPY metrics-navigation/metrics_navigation/ metrics_navigation/
USER cms
CMD ["python", "-m", "uvicorn", "metrics_navigation.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8017", "--no-access-log"]
