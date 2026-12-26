#!/bin/sh
set -e

ENV_DEV="docker/.env.dev"
COMPOSE="docker compose -f docker/dev/compose.yml --env-file $ENV_DEV --profile bundled-llama-cpp"

# alias | filename | approx size | download URL
# Matches the catalog in fireform-frontend/src/main/llamaCpp.ts
MODELS="Qwen2.5-1.5B-Instruct-Q4_K_M|Qwen2.5-1.5B-Instruct-Q4_K_M.gguf|~1.0GB|https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/qwen2.5-1.5b-instruct-q4_k_m.gguf
Qwen2.5-3B-Instruct-Q4_K_M|Qwen2.5-3B-Instruct-Q4_K_M.gguf|~2.0GB|https://huggingface.co/Qwen/Qwen2.5-3B-Instruct-GGUF/resolve/main/qwen2.5-3b-instruct-q4_k_m.gguf
Llama-3.2-3B-Instruct-Q4_K_M|Llama-3.2-3B-Instruct-Q4_K_M.gguf|~2.0GB|https://huggingface.co/bartowski/Llama-3.2-3B-Instruct-GGUF/resolve/main/Llama-3.2-3B-Instruct-Q4_K_M.gguf"

current_model=""
if [ -f "$ENV_DEV" ]; then
    current_model=$(grep -E '^LLAMA_CPP_MODEL_ALIAS=' "$ENV_DEV" | cut -d= -f2 | tr -d '[:space:]')
fi

echo ""
echo "Select llama.cpp GGUF model"
echo "==========================="
[ -n "$current_model" ] && echo "  Current: $current_model"
echo ""

i=1
printf '%s\n' "$MODELS" | while IFS='|' read -r alias filename size url; do
    if [ "$alias" = "$current_model" ]; then
        echo "  $i) $alias  $size  [current]"
    else
        echo "  $i) $alias  $size"
    fi
    i=$((i + 1))
done
total=$(printf '%s\n' "$MODELS" | wc -l | tr -d '[:space:]')
custom_choice=$((total + 1))
keep_choice=$((total + 2))
echo "  $custom_choice) Enter custom GGUF model URL"
echo "  $keep_choice) Keep current"
echo ""
printf "Choice [1-$keep_choice]: "
read -r choice

if [ "$choice" = "$keep_choice" ] || [ -z "$choice" ]; then
    echo "  Keeping current model: ${current_model:-Qwen2.5-1.5B-Instruct-Q4_K_M}"
    echo ""
    exit 0
fi

if [ "$choice" = "$custom_choice" ]; then
    printf "  Enter model alias (e.g. Qwen2.5-7B-Instruct-Q4_K_M): "
    read -r selected_alias
    printf "  Enter GGUF filename (e.g. model.gguf): "
    read -r selected_file
    printf "  Enter GGUF download URL: "
    read -r selected_url
    if [ -z "$selected_alias" ] || [ -z "$selected_file" ] || [ -z "$selected_url" ]; then
        echo "  Incomplete custom model details. Keeping current."
        echo ""
        exit 0
    fi
    selected_size="unknown size"
else
    if ! echo "$choice" | grep -qE '^[0-9]+$' || [ "$choice" -lt 1 ] || [ "$choice" -gt "$total" ]; then
        echo "  Invalid choice. Keeping current model."
        echo ""
        exit 0
    fi
    entry=$(printf '%s\n' "$MODELS" | sed -n "${choice}p")
    selected_alias=$(printf '%s\n' "$entry" | cut -d'|' -f1)
    selected_file=$(printf '%s\n' "$entry" | cut -d'|' -f2)
    selected_size=$(printf '%s\n' "$entry" | cut -d'|' -f3)
    selected_url=$(printf '%s\n' "$entry" | cut -d'|' -f4)
fi

update_env_var() {
    key="$1"
    val="$2"
    tmp=$(mktemp)
    if grep -qE "^${key}=" "$ENV_DEV"; then
        sed "s|^${key}=.*|${key}=${val}|" "$ENV_DEV" > "$tmp"
    else
        cat "$ENV_DEV" > "$tmp"
        printf "%s=%s\n" "$key" "$val" >> "$tmp"
    fi
    mv "$tmp" "$ENV_DEV"
}

update_env_var "LLAMA_CPP_MODEL_ALIAS" "$selected_alias"
update_env_var "LLAMA_CPP_MODELS" "$selected_alias"
update_env_var "LLAMA_CPP_MODEL_FILE" "$selected_file"
update_env_var "LLAMA_CPP_MODEL_URL" "$selected_url"

echo ""
echo "  llama.cpp model set to: $selected_alias ($selected_file, $selected_size)"

if $COMPOSE ps llama-cpp 2>/dev/null | grep -q "running"; then
    echo ""
    printf "  Download now and restart llama-cpp? [y/N] "
    read -r pull_answer
    case "$pull_answer" in
        [yY]*)
            echo ""
            $COMPOSE run --rm llama-model-init
            $COMPOSE up -d llama-cpp
            echo ""
            echo "  Model ready."
            ;;
        *)
            echo "  Skipped. Run 'make pull-model && make up' when ready."
            ;;
    esac
fi

echo ""
