# One image for both the API and the worker; the command differs.
#
# Installs from the two requirement files rather than from a package index,
# because there is no pyproject.toml in this repository and the earlier version
# of this file copied one. `uvicorn` is the server and `psycopg` is the driver
# the app tier talks to Postgres through; both are runtime, not test, needs.
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app

WORKDIR /app

COPY requirements-platform.txt requirements-api.txt ./
RUN pip install --no-cache-dir -r requirements-platform.txt -r requirements-api.txt \
    && pip install --no-cache-dir "uvicorn[standard]>=0.30" "psycopg[binary]>=3.1.0"

COPY . .

EXPOSE 8000

CMD ["uvicorn", "api.app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
