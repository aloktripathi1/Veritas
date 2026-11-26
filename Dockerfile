# syntax=docker/dockerfile:1
# Multi-stage, non-root. Dependencies are installed before the source is copied so a code change does not reinstall them.
FROM python:3.12-slim AS builder
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH
WORKDIR /build
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY pyproject.toml ./
COPY src ./src
RUN pip install --no-deps .

FROM python:3.12-slim AS runtime
ARG GIT_SHA=unknown
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PATH=/opt/venv/bin:$PATH SAKSHYA_GIT_SHA=$GIT_SHA \
    SAKSHYA_ENV=production SAKSHYA_HOST=0.0.0.0 SAKSHYA_DOCS_ROOT=/app/research_pack
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin app
COPY --from=builder /opt/venv /opt/venv
WORKDIR /app
COPY --chown=10001:10001 research_pack ./research_pack
USER 10001
EXPOSE 8000
# The platform injects PORT (Render does); 8000 otherwise.
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD python -c "import os,sys,urllib.request as u; sys.exit(0 if u.urlopen('http://127.0.0.1:%s/healthz' % os.environ.get('PORT','8000'), timeout=4).status == 200 else 1)"
CMD ["sakshya-api"]
