"""Benchmark settings.

Every value can be set as an environment variable. benchmark/.env is read
first if it exists; it is gitignored, so put your own llama.cpp server there:

    cp benchmark/.env.example benchmark/.env

Variables already set in the shell win over the .env file.

The model under test is configured by app.core.config (LLM_PROVIDER, LLM_MODEL,
LLAMA_CPP_BASE_URL, LLAMA_CPP_MODELS, LLM_TIMEOUT), which reads the environment
when it is first imported, so import this module before anything from `app`.
"""

import os

HERE = os.path.dirname(os.path.abspath(__file__))
ENV_FILE = os.path.join(HERE, ".env")


def load_env_file(path):
    """KEY=value lines into os.environ, without overriding what is already set."""
    if not os.path.exists(path):
        return
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


load_env_file(ENV_FILE)

# Default the app's LLM settings to local llama.cpp when not overridden.
os.environ.setdefault("LLM_PROVIDER", "llama_cpp")
os.environ.setdefault("LLAMA_CPP_BASE_URL", "http://127.0.0.1:8080/v1")
os.environ.setdefault("LLAMA_CPP_MODELS", "*")
os.environ.setdefault("LLM_MODEL", "Qwen/Qwen2.5-3B-Instruct-GGUF:Q4_K_M")

# --- LLM judge (llama.cpp OpenAI-compatible API) ---------------------------
# Defaults to the same llama.cpp server and model as the model under test.
JUDGE_BASE_URL = os.getenv(
    "JUDGE_BASE_URL",
    os.getenv("LLAMA_CPP_BASE_URL", "http://127.0.0.1:8080/v1"),
).rstrip("/")
JUDGE_MODEL = os.getenv("JUDGE_MODEL", os.getenv("LLM_MODEL", "Qwen/Qwen2.5-3B-Instruct-GGUF:Q4_K_M"))
JUDGE_API_KEY = os.getenv("JUDGE_API_KEY", os.getenv("LLAMA_CPP_API_KEY", "")).strip()
JUDGE_TIMEOUT_SECONDS = float(os.getenv("JUDGE_TIMEOUT_SECONDS", "300"))
JUDGE_MAX_TOKENS = int(os.getenv("JUDGE_MAX_TOKENS", "4096"))
