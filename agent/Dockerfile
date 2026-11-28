# Deployable agent image. Build from the repo root:
#   docker build -f agent/Dockerfile -t gc-agent .
FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.7.16 /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
COPY agent ./agent
RUN uv sync --frozen --no-dev
ENV PYTHONUNBUFFERED=1
CMD ["uv", "run", "--no-dev", "gc-agent"]
