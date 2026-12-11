FROM python:3.13-slim
ARG APP_VERSION=dev
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 APP_VERSION=${APP_VERSION}
LABEL org.opencontainers.image.revision=${APP_VERSION}
WORKDIR /app
COPY requirements-api.lock ./
RUN pip install --no-cache-dir -r requirements-api.lock
COPY search_api ./search_api
USER 10001:10001
EXPOSE 8000
CMD ["uvicorn", "search_api.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--log-config", "/app/search_api/logging.json"]
