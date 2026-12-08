# Hugging Face Spaces (Docker SDK). Spaces run the container as user 1000 on port 7860.
FROM python:3.12-slim

RUN useradd -m -u 1000 user
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Bake the embedding model into the image so cold starts don't download it.
ENV FASTEMBED_CACHE_PATH=/app/models
RUN python -c "from fastembed import TextEmbedding; TextEmbedding('BAAI/bge-small-en-v1.5', cache_dir='/app/models')"

COPY --chown=user . .
RUN chown -R user /app/models
USER user

# Local Qdrant inside the container (ephemeral). Set QDRANT_URL to a free Qdrant Cloud
# cluster to keep long-term memory across restarts.
ENV QDRANT_PATH=/tmp/qdrant \
    PIPELINE_DB=/app/data/none.db \
    DIGEST_OUT=/tmp/digest.json \
    PYTHONUNBUFFERED=1

EXPOSE 7860
CMD ["uvicorn", "tracker.api:app", "--host", "0.0.0.0", "--port", "7860"]
