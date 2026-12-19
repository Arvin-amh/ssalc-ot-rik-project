FROM mcr.microsoft.com/playwright/python:v1.59.0-noble

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

WORKDIR /app
COPY python/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && install -d -o pwuser -g pwuser /data

COPY python/*.py ./

USER pwuser
WORKDIR /data
ENTRYPOINT ["python", "/app/scheduler.py"]
CMD ["--headless"]
