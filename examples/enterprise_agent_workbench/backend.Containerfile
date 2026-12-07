FROM python:3.14-slim
COPY --from=ghcr.io/astral-sh/uv:0.13.13 /uv /uvx /bin/

ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:${PATH}"

WORKDIR /workspace
COPY pyproject.toml README.md LICENSE /workspace/
COPY src /workspace/src
COPY examples/enterprise_agent_workbench/pyproject.toml examples/enterprise_agent_workbench/uv.lock examples/enterprise_agent_workbench/.python-version /workspace/examples/enterprise_agent_workbench/
RUN uv sync --project examples/enterprise_agent_workbench --frozen --no-dev

COPY examples/enterprise_agent_workbench/backend /workspace/examples/enterprise_agent_workbench/backend
COPY examples/enterprise_agent_workbench/data /workspace/examples/enterprise_agent_workbench/data

WORKDIR /workspace/examples/enterprise_agent_workbench
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin app
USER app
EXPOSE 8000
CMD ["uvicorn", "backend.app:app", "--host", "0.0.0.0", "--port", "8000"]