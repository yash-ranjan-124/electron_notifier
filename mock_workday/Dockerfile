FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim
WORKDIR /srv
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev
COPY main.py ./
ENV PATH="/srv/.venv/bin:$PATH" PYTHONUNBUFFERED=1
RUN useradd --system appuser
USER appuser
EXPOSE 8100
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8100"]
