# Image de l'API FastAPI.
# Construite depuis la RACINE du dépôt :  docker build -f backend/Dockerfile -t mobility-backend .
FROM python:3.12-slim

# Pas de fichiers .pyc, logs affichés immédiatement (utile avec kubectl logs)
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# 1) Dépendances d'abord : cette couche reste en cache tant que
#    requirements.txt ne change pas, même si le code change.
COPY backend/requirements.txt ./requirements.txt
RUN pip install -r requirements.txt

# 2) Code ensuite
COPY backend/ ./backend/

# 3) Utilisateur non-root : si l'API est compromise, l'attaquant n'est pas root
RUN useradd --create-home --uid 10001 appuser
USER 10001

# Version injectée au build (tag de l'image), surchargée par Kubernetes si besoin
ARG APP_VERSION=dev
ENV APP_VERSION=${APP_VERSION}

EXPOSE 8000
CMD ["uvicorn", "backend.app.main:app", "--host", "0.0.0.0", "--port", "8000"]
