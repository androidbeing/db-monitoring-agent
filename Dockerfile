# One image, two entry points: the API (default) and the dashboard.
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /usr/local/bin/uv
WORKDIR /app

COPY . .
RUN uv sync --frozen --no-dev --all-extras

RUN useradd --create-home --uid 10001 app && chown -R app /app
USER app
ENV PATH="/app/.venv/bin:$PATH" PYTHONPATH=/app
EXPOSE 8000 8501
CMD ["dbsentinel-api"]
