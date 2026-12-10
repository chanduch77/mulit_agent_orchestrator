# One image recipe for every Python service in the uv workspace.
#   docker build -f infra/docker/python-service.Dockerfile --build-arg PACKAGE=market-data .
# The command is set per service (docker-compose `command:` locally, the ECS task definition on AWS).
FROM python:3.12-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.13.13 /uv /bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
ARG PACKAGE
COPY pyproject.toml uv.lock .python-version ./
COPY packages packages
COPY services services
COPY apps apps
RUN uv sync --frozen --no-dev --no-editable --package ${PACKAGE}

FROM python:3.12-slim
RUN useradd --system --uid 10001 app && mkdir -p /models && chown 10001 /models
COPY --from=build /app/.venv /app/.venv
COPY --from=build /app/apps /app/apps
ENV PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1 HF_HOME=/models/hf
WORKDIR /app
USER app
