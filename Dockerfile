# One image for the loader, the checks, the benchmark and the tests.
# Postgres is a separate service in docker-compose.yml; this image only needs a
# client library, not a server.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Both lists, not just the platform one: the loader also runs
# scripts/bootstrap.py, which hashes the first account's password with argon2,
# and scripts/check.py, which compares the product path against the service
# path. Installing only the platform list makes that container fail at the last
# step of the sequence it exists to run.
COPY requirements-platform.txt requirements-api.txt ./
RUN pip install --no-cache-dir -r requirements-platform.txt -r requirements-api.txt

COPY . .

# Derived data lives on a volume so a rebuild does not re-ingest 1.07M rows.
ENV ORA_DATA_DIR=/app/data/platform

CMD ["python", "scripts/load.py", "--as-of", "2011-12-09"]
