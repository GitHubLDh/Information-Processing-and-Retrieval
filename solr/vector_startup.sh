#!/usr/bin/env bash
set -euo pipefail

# Creates the passage vector core next to the existing "movies" core and
# applies its schema. The keyword index is left completely alone, so P1's
# tuning and the frozen M2 runs are unaffected.
#
# Run solr/startup.sh FIRST. That script deletes and recreates the container,
# so running it afterwards would wipe this core.
#
#   bash solr/startup.sh          # keyword core, only if not already running
#   bash solr/vector_startup.sh   # this script
#   python3 scripts/index_vectors.py

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"

CORE="movies_vec"
CONTAINER="solr_pri"
SOLR_URL="http://localhost:8983/solr/$CORE"
SCHEMA_FILE="$SCRIPT_DIR/vector_schema.json"

check_command() {
    command -v "$1" >/dev/null 2>&1 || {
        echo "Required command not found: $1" >&2
        exit 1
    }
}

check_command docker
check_command curl
check_command jq

[[ -f "$SCHEMA_FILE" ]] || { echo "Missing $SCHEMA_FILE" >&2; exit 1; }

if ! docker ps --format '{{.Names}}' | grep -qx "$CONTAINER"; then
    echo "Container '$CONTAINER' is not running. Run solr/startup.sh first." >&2
    exit 1
fi

if curl --fail --silent "$SOLR_URL/select?q=*:*&rows=0" >/dev/null 2>&1; then
    echo "Core '$CORE' already exists. Delete it first if you want a clean rebuild:"
    echo "  docker exec $CONTAINER solr delete -c $CORE"
    exit 1
fi

echo "Creating core '$CORE'..."
docker exec "$CONTAINER" solr create -c "$CORE" >/dev/null

echo "Waiting for core..."
ready=false
for _ in {1..30}; do
    if curl --fail --silent "$SOLR_URL/select?q=*:*&rows=0" >/dev/null 2>&1; then
        ready=true
        break
    fi
    sleep 2
done
[[ "$ready" == true ]] || { echo "Core did not become ready: $SOLR_URL" >&2; exit 1; }

echo "Applying schema..."
if ! response=$(curl --silent --show-error --fail-with-body \
    -X POST \
    -H 'Content-Type: application/json' \
    --data-binary "@$SCHEMA_FILE" \
    "$SOLR_URL/schema"); then
    echo "$response" >&2
    exit 1
fi

if [[ "$(jq -r '.responseHeader.status // 1' <<<"$response")" != "0" ]]; then
    echo "$response" | jq .
    exit 1
fi

echo "Core '$CORE' is ready and empty."
echo "Next: python3 scripts/index_vectors.py"
