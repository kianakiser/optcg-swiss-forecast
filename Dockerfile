# Build with --platform linux/amd64; Hopsworks' Delta client has no Linux ARM64 wheel.
FROM mirror.gcr.io/library/python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64 AS runtime

COPY --from=ghcr.io/astral-sh/uv:0.12.16 /uv /usr/local/bin/uv
WORKDIR /app
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_PYTHON_DOWNLOADS=never \
    UV_NO_CACHE=1 \
    PATH="/app/.venv/bin:$PATH"

COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY src/ src/
COPY config/ config/
RUN uv sync --locked --no-dev --no-editable

RUN useradd --create-home --uid 10001 app \
    && mkdir data \
    && chown app:app data
USER app
ENV HOME=/home/app

# The web service runs one worker, with a single checked copy of the model.
FROM runtime AS inference
# Fetch card names once. Prediction requests only use the local lookup.
RUN python -m optcg.inference.labels
ENV PORT=8080 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
EXPOSE 8080
CMD ["sh", "-c", "exec uvicorn optcg.inference.api:app --host 0.0.0.0 --port \"$PORT\" --no-access-log"]

# Keep the existing feature job as the default Docker build.
FROM runtime AS features
ENTRYPOINT ["python", "-m", "optcg.features.run"]
CMD ["--help"]
