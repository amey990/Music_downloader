FROM python:3.14-slim

ENV HOST=0.0.0.0 \
    PORT=8765 \
    OPEN_BROWSER=0 \
    DEFAULT_OUTPUT_DIR=/data/downloads \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt

COPY app.py README.md ./

RUN mkdir -p /data/downloads
VOLUME ["/data/downloads"]

EXPOSE 8765

CMD ["python", "app.py"]
