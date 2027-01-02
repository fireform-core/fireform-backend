# Deployment Guide

This guide covers deploying FireForm using Docker. By the end, you will have the full FireForm stack (FastAPI server + `llama.cpp` AI engine) running on any machine with a single command.

## Prerequisites

| Requirement | Version | Install |
| :--- | :--- | :--- |
| Docker Desktop | 26.x or newer | [docker.com/get-started](https://www.docker.com/get-started/) |
| WSL2 (Windows) | Latest | `wsl --update` |
| Git | Any | [git-scm.com](https://git-scm.com/) |
| Disk space | ~6GB free | For Docker images + LLM model |
| RAM | 8GB min | 16GB recommended |

## Quick Start (Recommended)

```bash
# 1. Clone the repository
git clone https://github.com/fireform-core/FireForm
cd FireForm

# 2. First-time setup (creates docker/.env.dev, picks a model)
make init

# 3. Build, start everything and pull the AI model (one-time download)
make fireform

# 4. Open FireForm
#    API + Swagger docs:  http://localhost:8000/docs
#    Frontend:            run the separate fireform-frontend repo (npm run dev)
```

## Production Deployment (Station Intranet)

For deployment on a Linux station server:

1.  **Configure env:** Copy `docker/.env.example` to `docker/.env.prod` and set production values (`DATABASE_URL`, `FRONTEND_ORIGINS`, `APP_PORT`, `LLAMA_CPP_BASE_URL=http://llama-cpp:8080/v1`, `LLAMA_CPP_MODELS=Qwen2.5-1.5B-Instruct-Q4_K_M`).
2.  **Start services:** `docker compose -f docker/prod/compose.yml -f docker/prod/compose.postgres.yml --env-file docker/.env.prod up -d` (leave out `compose.postgres.yml` if `DATABASE_URL` points at an existing PostgreSQL server). On first start, `llama-model-init` downloads the configured GGUF model into the `llama_models` volume before `llama-cpp` launches.
3.  **Access:** The FireForm API is now accessible at `http://<station-server-ip>:8000`

**HTTPS Note:** For HTTPS, point your department's reverse proxy (nginx/Apache) to port 8000.

## Known Limitations

- **PostgreSQL** is the database (`docker/prod/compose.postgres.yml` for a bundled instance).
- **Model download** (~1GB for the default `Qwen2.5-1.5B-Instruct-Q4_K_M.gguf`) is required on first run and handled automatically by `llama-model-init`.
- **CPU inference** is used by default (`ghcr.io/ggml-org/llama.cpp:server`). To use GPU acceleration, override `LLAMA_CPP_IMAGE` in `docker/.env.prod` (e.g., a CUDA tag). Ollama remains supported as an optional external provider via `OLLAMA_MODELS=*` and `OLLAMA_HOST`.
