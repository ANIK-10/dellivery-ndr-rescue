FROM python:3.13-slim
WORKDIR /srv
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 DB_PATH=/data/ndr.db
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app app
COPY config config
# Only the customer pack that "Simulate 10 customers" plays; the rest of evals/ stays out of the image.
COPY evals/sample_conversations.jsonl evals/sample_conversations.jsonl
RUN mkdir -p /data
EXPOSE 8000
# One worker on purpose: the rate limiter, the locks and SQLite all live in this one process.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1 --no-access-log"]
