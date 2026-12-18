# Backend FastAPI — image de production (deps runtime uniquement).
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /srv

# Le code est nécessaire pour que setuptools découvre le package « app » à l'install.
COPY pyproject.toml ./
COPY app ./app
RUN pip install --upgrade pip && pip install .

# Migrations Alembic (service `migrate`).
COPY alembic.ini ./
COPY migrations ./migrations

EXPOSE 8000

# Jamais root à l'exécution : rien n'est écrit sur le disque de l'image.
RUN useradd --system --uid 10001 --no-create-home djeli
USER djeli

# Surchargé par docker-compose (uvicorn / alembic upgrade head).
# --ws websockets-sansio : l'implémentation par défaut coupe la session quand un pong et de
# l'audio partent en même temps vers un client lent (tests/test_ws_server.py).
CMD ["uvicorn", "app.interface.main:app", "--ws", "websockets-sansio", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
