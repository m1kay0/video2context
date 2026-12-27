FROM node:24-bookworm-slim AS node
FROM python:3.12-slim-bookworm
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/LICENSE /usr/local/share/doc/node/LICENSE
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg tesseract-ocr tesseract-ocr-rus tesseract-ocr-ukr tesseract-ocr-pol tesseract-ocr-spa ca-certificates && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt requirements-web.txt ./
RUN pip install --no-cache-dir -r requirements-web.txt && useradd --uid 10001 --create-home v2c && mkdir -p /data && chown v2c:v2c /data
COPY webapp.py web_contract.py budget.py config.py telemetry.py engine.py media.py exporter.py study.py yttext.py ./
COPY web/ ./web/
USER v2c
ENV V2C_HOME=/data HF_HOME=/data/models V2C_BIND=0.0.0.0 V2C_PORT=8080 PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
EXPOSE 8080
CMD ["python", "webapp.py"]
