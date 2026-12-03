# Prebuilt sandbox image: everything an agent needs is baked in, so a sandbox
# only has to start a container + copy the cached repo (no installs at runtime).
FROM python:3.12-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends git ripgrep nodejs npm \
 && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir pytest pytest-timeout

RUN git config --global user.email "agent@harness.local" \
 && git config --global user.name "harness-agent" \
 && git config --global --add safe.directory '*'

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /workspace
CMD ["sleep", "infinity"]
