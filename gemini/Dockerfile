FROM python:3.13-slim
WORKDIR /app
COPY gemini/requirements.txt gemini/
RUN pip install --no-cache-dir -r gemini/requirements.txt
COPY skills/kroger-grocery/scripts/kroger.py skills/kroger-grocery/scripts/
COPY gemini/server.py gemini/personal.py gemini/
USER 65532:65532
CMD ["sh", "-c", "exec python -m uvicorn gemini.server:create_app --factory --host 0.0.0.0 --port ${PORT:-8080} --no-access-log"]
