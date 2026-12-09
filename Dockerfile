FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MILO_DISABLE_BACKGROUND_REMINDER_WORKER=0

WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt || \
    pip install --no-cache-dir fastapi uvicorn pydantic requests beautifulsoup4 pandas numpy pypdf reportlab pillow scikit-learn

COPY . .

EXPOSE 8770
CMD ["python", "-B", "scripts/launch_milo_control_room.py", "--workspace", "/app", "--port", "8770", "--serve-only"]
