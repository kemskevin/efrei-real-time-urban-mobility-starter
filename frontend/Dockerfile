# Image du tableau de bord Streamlit.
# Construite depuis la RACINE du dépôt :  docker build -f frontend/Dockerfile -t mobility-frontend .
FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    STREAMLIT_BROWSER_GATHER_USAGE_STATS=false \
    STREAMLIT_SERVER_HEADLESS=true

WORKDIR /app

# 1) Dépendances (couche en cache tant que le fichier ne change pas)
COPY frontend/requirements-python.txt ./requirements.txt
RUN pip install -r requirements.txt

# 2) Code : uniquement le tableau de bord (il ne parle qu'à l'API)
COPY frontend/ ./frontend/

# 3) Utilisateur non-root
RUN useradd --create-home --uid 10001 appuser
USER 10001

ARG APP_VERSION=dev
ENV APP_VERSION=${APP_VERSION}

EXPOSE 8501
CMD ["streamlit", "run", "frontend/app.py", "--server.port=8501", "--server.address=0.0.0.0"]
