FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

WORKDIR /app
COPY python/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && playwright install --with-deps --only-shell chromium \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home runner \
    && install -d -o runner -g runner /data

COPY python/*.py ./

USER runner
WORKDIR /data
ENTRYPOINT ["python", "/app/scheduler.py"]
CMD ["--headless"]
