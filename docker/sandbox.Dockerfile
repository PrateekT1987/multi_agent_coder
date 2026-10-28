FROM python:3.11-slim

# Preinstall the stack the greenfield planner generates so sandbox test runs
# only pip-install extras (and usually need no network at all).
RUN pip install --no-cache-dir \
    fastapi>=0.110 \
    uvicorn>=0.30 \
    pydantic>=2.7 \
    pydantic-settings>=2.4 \
    sqlalchemy>=2.0 \
    httpx>=0.27 \
    python-dotenv>=1.0 \
    pytest>=8.0 \
    pytest-asyncio>=0.23 \
    requests>=2.31

WORKDIR /ws
