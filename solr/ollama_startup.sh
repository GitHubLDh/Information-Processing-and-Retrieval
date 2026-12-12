#!/usr/bin/env bash
set -euo pipefail

# Optional: runs Ollama in Docker for HyDE on NEW queries.
#
# HyDE asks a language model to write a hypothetical plot and review for the
# need, then searches with that text. The five evaluation needs already have
# theirs saved in queries/hyde/, so the evaluation, the HyDE run and HyDE on
# Q1-Q5 in the search page work without this. Only a new query typed into the
# search page with HyDE selected needs a running model.
#
# This starts the official ollama/ollama image as container "ollama_pri" on
# port 11434 (where search/hyde.py looks, override with PRI_OLLAMA_URL) and
# downloads the model once into the Docker volume "ollama_pri" (about 5 GB),
# so later starts are instant. No Ollama install is needed on the host.
#
#   bash solr/ollama_startup.sh                     # llama3.1:8b
#   PRI_HYDE_MODEL=llama3.2:3b bash solr/ollama_startup.sh   # smaller model
#
# With an NVIDIA GPU and the NVIDIA Container Toolkit, set OLLAMA_GPU=1 to
# pass it through; otherwise the model runs on the CPU (slower, but works).

CONTAINER="ollama_pri"
VOLUME="ollama_pri"
IMAGE="${OLLAMA_IMAGE:-ollama/ollama:latest}"
MODEL="${PRI_HYDE_MODEL:-llama3.1:8b}"
URL="http://localhost:11434"

command -v docker >/dev/null 2>&1 || { echo "Required command not found: docker" >&2; exit 1; }
command -v curl >/dev/null 2>&1 || { echo "Required command not found: curl" >&2; exit 1; }

if docker ps --format '{{.Names}}' | grep -qx "$CONTAINER"; then
    echo "Container '$CONTAINER' is already running."
elif docker ps -a --format '{{.Names}}' | grep -qx "$CONTAINER"; then
    echo "Starting existing container '$CONTAINER'..."
    docker start "$CONTAINER" >/dev/null
else
    gpu_args=()
    [[ "${OLLAMA_GPU:-0}" == "1" ]] && gpu_args=(--gpus=all)
    echo "Creating container '$CONTAINER' from $IMAGE..."
    docker run -d --name "$CONTAINER" "${gpu_args[@]}" \
        -p 11434:11434 -v "$VOLUME:/root/.ollama" "$IMAGE" >/dev/null
fi

echo "Waiting for Ollama at $URL..."
ready=false
for _ in {1..60}; do
    if curl --fail --silent "$URL/api/version" >/dev/null 2>&1; then
        ready=true
        break
    fi
    sleep 2
done
[[ "$ready" == true ]] || { echo "Ollama did not answer at $URL" >&2; exit 1; }

if docker exec "$CONTAINER" ollama list | awk 'NR > 1 {print $1}' | grep -qx "$MODEL"; then
    echo "Model '$MODEL' is already downloaded."
else
    echo "Downloading model '$MODEL' (once; about 5 GB for llama3.1:8b)..."
    docker exec "$CONTAINER" ollama pull "$MODEL"
fi

echo "Ollama is ready at $URL with model '$MODEL'."
echo "Stop it with: docker stop $CONTAINER   (the model stays in volume '$VOLUME')"
