FROM python:3.11-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY backend ./backend
COPY frontend ./frontend
COPY elastic ./elastic
ENV LOG_FORMAT=json LINKGUARD_DB=/state/linkguard.db LINKGUARD_LOG_DIR=/state/logs
VOLUME /state
WORKDIR /app/backend
EXPOSE 8000
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]
