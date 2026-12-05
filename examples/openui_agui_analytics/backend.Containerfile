FROM python:3.14-slim
COPY --from=ghcr.io/astral-sh/uv:0.12.23 /uv /uvx /bin/

ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:${PATH}"

WORKDIR /workspace
COPY pyproject.toml README.md LICENSE /workspace/
COPY src /workspace/src
COPY examples/openui_agui_analytics/pyproject.toml examples/openui_agui_analytics/uv.lock /workspace/examples/openui_agui_analytics/
RUN uv sync --project examples/openui_agui_analytics --frozen --no-dev

COPY examples/openui_agui_analytics/backend /workspace/examples/openui_agui_analytics/backend

WORKDIR /workspace/examples/openui_agui_analytics
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin app
USER app
EXPOSE 8000
CMD ["uvicorn", "backend.app:app", "--host", "0.0.0.0", "--port", "8000"]
