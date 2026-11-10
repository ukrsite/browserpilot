# Wire-mock sidecar image (compose test stack only, plan S7a: WIRE).
# Build context is the repository root:  docker build -f tests/fixtures/wire_server/Dockerfile .
# Carries the backend package (the scripted engine + provider contracts). The server code itself is mounted at
# runtime (/wire, docker-compose.test.yml): .dockerignore keeps tests/ out of every image build, which keeps even
# the test stack's images free of test code (TC-S.11 surface discipline) -- the mount is how tap already runs too.
# digest-pinned (S9 supply chain)
FROM python:3.12-slim@sha256:4840d514c583a4d3d8cad3940e68dee6f0f6f3635c12fcd0a3d74c21a5b93a54 AS base
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/opt/venv PATH=/opt/venv/bin:$PATH
RUN pip install --no-cache-dir uv==0.13.6
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY backend/pyproject.toml backend/pyproject.toml
COPY mock_app/pyproject.toml mock_app/pyproject.toml
COPY backend/src backend/src
COPY mock_app/src mock_app/src
RUN uv sync --frozen --no-dev --package browserpilot
USER 65534:65534
EXPOSE 8090
CMD ["python", "/wire/server.py"]
