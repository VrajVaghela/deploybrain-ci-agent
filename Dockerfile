FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    CLASSIFIER_PATH=/app/ml/classifier.joblib

WORKDIR /app

# lightgbm requires libgomp1 on Debian slim images.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --shell /bin/bash appuser

COPY pyproject.toml README.md ./
COPY src ./src
COPY dashboard ./dashboard
COPY ml ./ml

RUN pip install --no-cache-dir ".[observability,dashboard]" \
    && chown -R appuser:appuser /app

USER appuser

EXPOSE 8000 8501

CMD ["uvicorn", "deploybrain.ingestion.main:app", "--host", "0.0.0.0", "--port", "8000"]
