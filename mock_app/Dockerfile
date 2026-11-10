# Mock business app image (UI, verify API, migrations). Build context is the repository root.
# digest-pinned (S9 supply chain)
FROM python:3.12-slim@sha256:4840d514c583a4d3d8cad3940e68dee6f0f6f3635c12fcd0a3d74c21a5b93a54
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/opt/venv PATH=/opt/venv/bin:$PATH
RUN pip install --no-cache-dir uv==0.13.6
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY backend/pyproject.toml backend/pyproject.toml
COPY mock_app/pyproject.toml mock_app/pyproject.toml
COPY backend/src backend/src
COPY mock_app/src mock_app/src
RUN uv sync --frozen --no-dev --package mock-app
COPY mock_app/alembic.ini mock_app/alembic.ini
COPY mock_app/alembic mock_app/alembic
RUN useradd --system --uid 10001 --home-dir /nonexistent --no-create-home app
USER app
CMD ["mock-app-ui"]
