FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    WLP_PORT=8780

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .

EXPOSE 8780
CMD ["sh", "-c", "python -m wlp serve --host 0.0.0.0 --port ${WLP_PORT:-8780}"]
