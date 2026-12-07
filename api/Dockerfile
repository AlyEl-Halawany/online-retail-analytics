# One image for both the API and the worker; the command differs.
#
# NOT EXECUTED in the environment this branch was written in (no Docker
# daemon). It is written to be obvious rather than clever: one Python base, the
# repo copied in, the entry point chosen by the compose file.
FROM python:3.11-slim

WORKDIR /app

# The dependency list lives in the shared pyproject, which this branch may not
# edit; see api/README.md for what it needs to contain.
COPY pyproject.toml ./
COPY api ./api
COPY auth ./auth
COPY worker ./worker
COPY cip ./cip

RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -e . \
    && pip install --no-cache-dir fastapi pydantic uvicorn pyjwt argon2-cffi "psycopg[binary]"

EXPOSE 8000

CMD ["uvicorn", "api.app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
