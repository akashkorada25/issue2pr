# Sandbox image the agent's commands run in (--runner docker).
# Build:  docker build -t issue2pr-sandbox:latest docker/
FROM python:3.12-slim
RUN pip install --no-cache-dir pytest==8.* ruff mypy \
 && useradd --create-home --uid 1000 agent \
 && apt-get update && apt-get install -y --no-install-recommends git \
 && rm -rf /var/lib/apt/lists/*
USER agent
WORKDIR /work
