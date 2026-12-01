# syntax=docker/dockerfile:1
# Runs the pipeline CLI in a container. Build from the repository root:
#   docker build -f infra/docker/Dockerfile -t customer-data-onboarding .
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
RUN useradd --create-home --uid 10001 --shell /usr/sbin/nologin app
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY --chown=app:app onboard.py ./
COPY --chown=app:app src ./src
COPY --chown=app:app scripts ./scripts
COPY --chown=app:app config ./config
RUN mkdir -p data && chown app:app data
USER app
ENTRYPOINT ["python3", "onboard.py"]
CMD ["--help"]
