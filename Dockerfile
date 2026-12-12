# syntax=docker/dockerfile:1
FROM python:3.12-slim

ARG INSTALL_DEV=false
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends libpq5 curl ffmpeg tesseract-ocr tesseract-ocr-fas \
    && rm -rf /var/lib/apt/lists/*

COPY requirements/ requirements/
RUN if [ "$INSTALL_DEV" = "true" ]; then pip install -r requirements/dev.txt; \
    else pip install -r requirements/base.txt; fi
# headless Chromium for official PDFs (step 3.9), with its system libraries
RUN playwright install --with-deps chromium && rm -rf /var/lib/apt/lists/*

COPY . .

RUN useradd --create-home --uid 1000 app && chown -R app:app /app
USER app

EXPOSE 8000
CMD ["daphne", "-b", "0.0.0.0", "-p", "8000", "karghahyar.asgi:application"]
