FROM python:3.12-slim

WORKDIR /app
COPY services/controller/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY services/controller/app ./app
COPY sql ./sql

CMD ["sh", "-c", "python -m app.init_db && uvicorn app.main:app --host 0.0.0.0 --port 18000"]
