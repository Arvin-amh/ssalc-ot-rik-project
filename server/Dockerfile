FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    HOST=0.0.0.0 DATA_DIR=/data CHROMIUM_PATH=/usr/bin/chromium

# Debian's Chromium, because Playwright's own download is refused in some countries.
RUN apt-get update \
    && apt-get install -y --no-install-recommends chromium fonts-noto-core \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home runner \
    && install -d -o runner -g runner -m 700 /data

WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app app
COPY web web
COPY brand brand

USER runner
EXPOSE 8000
CMD ["python", "-m", "app.main"]
