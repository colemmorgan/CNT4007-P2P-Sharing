# Image for running peers in Docker.
# Python plus iproute2, which provides `tc`. The compose files use tc to cap
# each container's upload speed so choking is visible in the logs.
FROM python:3.11-slim
RUN apt-get update && apt-get install -y --no-install-recommends iproute2     && rm -rf /var/lib/apt/lists/*
