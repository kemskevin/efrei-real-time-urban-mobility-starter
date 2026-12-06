# Image du pipeline ETL (exécutée par un CronJob Kubernetes toutes les 5 min).
# Construite depuis la RACINE du dépôt :  docker build -f data_pipeline/Dockerfile -t mobility-etl .
FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# 1) Dépendances (couche mise en cache tant que requirements.txt ne change pas)
COPY data_pipeline/requirements.txt ./requirements.txt
RUN pip install -r requirements.txt

# 2) Code : clients API du starter, pipeline, schémas des deux bases
COPY starter/ ./starter/
COPY data_pipeline/ ./data_pipeline/
COPY database/ ./database/

# 3) Utilisateur non-root
RUN useradd --no-create-home --uid 10001 appuser
USER 10001

ARG APP_VERSION=dev
ENV APP_VERSION=${APP_VERSION}

# Un passage puis sortie : code retour 0 (succès) ou 1 (échec) lu par le Job
CMD ["python", "-m", "data_pipeline.run"]
