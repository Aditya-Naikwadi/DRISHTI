FROM node:22-bookworm-slim AS ui
WORKDIR /ui
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/src ./src
COPY frontend/public ./public
COPY frontend/index.html frontend/vite.config.ts frontend/tsconfig.json ./
RUN npm run build

FROM python:3.12-slim-bookworm AS runtime
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 && rm -rf /var/lib/apt/lists/*
COPY api/requirements.txt ./api/
RUN python -m pip install --no-cache-dir --extra-index-url https://download.pytorch.org/whl/cpu -r api/requirements.txt
RUN apt-get update && apt-get install -y --no-install-recommends libexpat1 && rm -rf /var/lib/apt/lists/*
COPY api ./api
COPY migrations ./migrations
COPY tools ./tools
COPY --from=ui /ui/dist ./frontend/dist
USER 10001
EXPOSE 8000
CMD ["python","-m","uvicorn","api.main:app","--host","0.0.0.0","--port","8000"]

FROM runtime AS test
USER root
COPY tests ./tests
USER 10001
CMD ["python","-m","tests.integration"]
