.PHONY: help init fireform fireform-native build up up-native native-banner down logs logs-app logs-llama logs-worker shell pull-model test clean super-clean status ready-banner wait-healthy sync docs

# Bundled llama.cpp is behind a compose profile. COMPOSE includes it, so every
# standard target runs the full in-Docker stack. COMPOSE_NATIVE leaves it out,
# for a llama-server on the host or a remote server (see fireform-native).
ENV_DEV        = docker/.env.dev
ENV_FILE_ARG   = $(if $(wildcard $(ENV_DEV)),--env-file $(ENV_DEV),)
COMPOSE        = docker compose -f docker/dev/compose.yml $(ENV_FILE_ARG) --profile bundled-llama-cpp
COMPOSE_NATIVE = docker compose -f docker/dev/compose.yml $(ENV_FILE_ARG)

# Read LLAMA_CPP_MODEL_ALIAS from .env.dev at runtime; fall back to default if file absent.
LLAMA_CPP_MODEL_ALIAS = $(or $(shell grep -E '^LLAMA_CPP_MODEL_ALIAS=' $(ENV_DEV) 2>/dev/null | cut -d= -f2 | tr -d '[:space:]'),Qwen2.5-1.5B-Instruct-Q4_K_M)
LLAMA_CPP_MODEL_FILE  = $(or $(shell grep -E '^LLAMA_CPP_MODEL_FILE=' $(ENV_DEV) 2>/dev/null | cut -d= -f2 | tr -d '[:space:]'),Qwen2.5-1.5B-Instruct-Q4_K_M.gguf)

help:
	@printf '%s\n' \
	'    ______                ______                     ' \
	'   / ____/(_)_______     / ____/___  _________ ___ ' \
	'  / /_   / // ___/ _ \  / /_  / __ \/ ___/ __ `__ \' \
	' / __/  / // /  /  __/ / __/ / /_/ / /  / / / / / /' \
	'/_/    /_//_/   \___/ /_/    \____/_/  /_/ /_/ /_/ ' \
	''
	@echo ""
	@echo "FireForm Development Commands"
	@echo "=============================="
	@echo "make init         - First-time setup: check deps, create .env.dev, pick model"
	@echo "make fireform     - Build images, download GGUF model, start containers"
	@echo "make fireform-native - Same, without the llama.cpp container or model download"
	@echo "                    (uses LLAMA_CPP_BASE_URL from .env.dev: host or remote server)"
	@echo "make build        - Build Docker images"
	@echo "make up           - Start all containers (detached)"
	@echo "make up-native    - Start all containers except llama.cpp (detached)"
	@echo "make down         - Stop all containers"
	@echo "make sync         - Fast-install new requirements.txt deps into running app (no rebuild)"
	@echo "make status       - Show compact container health summary"
	@echo "make logs         - Stream all container logs"
	@echo "make logs-app     - Stream app container logs"
	@echo "make logs-llama   - Stream llama.cpp container logs"
	@echo "make logs-worker  - Stream Celery worker logs"
	@echo "make shell        - Open shell in running app container"
	@echo "make pull-model   - Download GGUF model from .env.dev ($(LLAMA_CPP_MODEL_FILE))"
	@echo "make test         - Run test suite"
	@echo "make docs         - Serve interactive API docs from the OpenAPI contract"
	@echo "make migrate      - Run pending Alembic migrations"
	@echo "make migration    - Generate new migration (msg='description')"
	@echo "make clean        - Stop containers (preserves volumes)"
	@echo "make super-clean  - [CAUTION] Stop containers, delete volumes, prune Docker"

init:
	@chmod +x scripts/check-deps.sh scripts/init-env.sh scripts/select-model.sh
	@sh scripts/check-deps.sh
	@sh scripts/init-env.sh
	@sh scripts/select-model.sh
	@printf "Build containers and pull model now? [y/N] "; \
	read answer; \
	case "$$answer" in \
		[yY]*) $(MAKE) fireform ;; \
		*) echo "Run 'make fireform' when ready." ;; \
	esac

fireform:
	@$(COMPOSE) up -d --build
	@$(MAKE) --no-print-directory ready-banner

# No llama.cpp container and no model download: the app and worker use
# LLAMA_CPP_BASE_URL from .env.dev, which must point at a running llama-server.
fireform-native:
	@$(COMPOSE_NATIVE) up -d --build
	@$(MAKE) --no-print-directory native-banner

build:
	@$(COMPOSE) build

up:
	@$(COMPOSE) up -d
	@$(MAKE) --no-print-directory ready-banner

up-native:
	@$(COMPOSE_NATIVE) up -d
	@$(MAKE) --no-print-directory native-banner

native-banner:
	@echo ""
	@echo "llama.cpp is not in Docker. Using LLAMA_CPP_BASE_URL from $(ENV_DEV):"
	@echo "   $$(grep -E '^LLAMA_CPP_BASE_URL=' $(ENV_DEV) 2>/dev/null | cut -d= -f2)"
	@echo "Make sure $(LLAMA_CPP_MODEL_ALIAS) is loaded there. For llama-server on this machine:"
	@echo "   llama-server --model $(LLAMA_CPP_MODEL_FILE) --alias $(LLAMA_CPP_MODEL_ALIAS) --host 0.0.0.0 --port 8080 --ctx-size 32768"
	@echo "   LLAMA_CPP_BASE_URL=http://host.docker.internal:8080/v1   (in $(ENV_DEV))"
	@$(MAKE) --no-print-directory ready-banner

# Fast path for "I added a package": install the delta into the running container
# (no image rebuild, no 1.6GB layer re-export). uv installs only what's missing in
sync:
	@$(COMPOSE) exec -T app sh -c "UV_TORCH_BACKEND=cpu uv pip install --system -r requirements.txt"

status:
	@$(COMPOSE) ps --format 'table {{.Service}}\t{{.Status}}'

# Poll the API health endpoint so the banner only prints once the app answers.
# APP_PORT comes from .env.dev like OLLAMA_MODEL (compose maps ${APP_PORT:-8000}).
APP_PORT       = $(or $(shell grep -E '^APP_PORT=' $(ENV_DEV) 2>/dev/null | cut -d= -f2 | tr -d '[:space:]'),8000)
HEALTH_URL     ?= http://localhost:$(APP_PORT)/api/v1/health
HEALTH_TIMEOUT ?= 120

wait-healthy:
	@printf "Waiting for the API at $(HEALTH_URL) "; \
	start=$$(date +%s); \
	until curl -fsS --max-time 5 -o /dev/null "$(HEALTH_URL)" 2>/dev/null; do \
		if [ $$(( $$(date +%s) - start )) -ge $(HEALTH_TIMEOUT) ]; then \
			echo ""; \
			echo "FireForm did not become healthy within $(HEALTH_TIMEOUT)s. Run 'make logs-app' to see why."; \
			exit 1; \
		fi; \
		printf "."; sleep 2; \
	done; \
	echo "up."

ready-banner: wait-healthy
	@echo ""
	@echo "FireForm is ready!"
	@echo "   API:      http://localhost:8000"
	@echo "   API Docs: http://localhost:8000/docs"
	@echo ""
	@echo "Run 'make logs' to view live logs, 'make down' to stop."

down:
	@$(COMPOSE) down --remove-orphans

logs:
	@$(COMPOSE) logs -f

logs-app:
	@$(COMPOSE) logs -f app

logs-llama:
	@$(COMPOSE) logs -f llama-cpp

logs-worker:
	@$(COMPOSE) logs -f celery-worker

shell:
	@$(COMPOSE) exec app /bin/sh

pull-model:
	@$(COMPOSE) run --rm llama-model-init

test:
	@$(COMPOSE) exec -T app python3 -m pytest tests/ -v

docs:
	@echo "Serving Swagger UI from contracts/openapi.yaml at http://localhost:8088"
	@npx --yes swagger-ui-watcher contracts/openapi.yaml --port 8088

migrate:
	@$(COMPOSE) exec -T app alembic upgrade head

migration:
	@$(COMPOSE) exec -T app alembic revision --autogenerate -m "$(msg)"

clean:
	@$(COMPOSE) down

super-clean:
	@echo "WARNING: this will delete all volumes (database, uploads, model weights)."
	@$(COMPOSE) down -v
	@docker system prune -f
