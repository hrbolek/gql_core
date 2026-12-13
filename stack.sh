#!/usr/bin/env bash
#
# Operate the auth_core stack.
#
# One compose project holds all three implementations, each with its own
# database and its own network, plus the Locust load test. This script wraps the
# commands that are easy to get wrong.
#
# Usage:
#
#   ./stack.sh up                 build and start all three
#   ./stack.sh pull               use the published images instead of a build
#   ./stack.sh down               stop all three, keep the data
#   ./stack.sh destroy            stop all three and delete every database
#   ./stack.sh status             health of every implementation
#   ./stack.sh logs <target>      follow the log of one implementation
#   ./stack.sh conformance        run the shared contract against all three
#   ./stack.sh loadtest           staircase load test, all three at once
#   ./stack.sh loadtest-ui        Locust web UI on :8089
#   ./stack.sh benchmark [mode]   full benchmark with CSV export
#
# <target> is one of: python, dotnet, rust
# <mode> is one of: parallel (default), sequential
#
# The load test is driven by the `AuthCoreShape` staircase in the locustfile, so
# every implementation sees the same user count at the same second. Override the
# staircase with AUTH_CORE_STAGES=10:30,25:30,50:60,0:5, or disable it with
# AUTH_CORE_SHAPE=off to use the Locust flags.
#
# The secrets come from `.env`; copy `.env.example` and edit it first.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

TARGETS=(python dotnet rust)

declare -A SERVICES=(
    [python]=auth-python
    [dotnet]=auth-dotnet
    [rust]=auth-rust
)

declare -A PORTS=(
    [python]=8001
    [dotnet]=8002
    [rust]=8003
)

require_env() {
    if [ ! -f .env ]; then
        echo "error: .env is missing. Copy .env.example and edit the secrets." >&2
        exit 1
    fi
}

usage() {
    sed -n '3,30p' "$0" | sed 's/^# \{0,1\}//'
    exit 1
}

command="${1:-}"
shift || true

case "$command" in
    up)
        require_env
        docker compose --env-file .env up -d --build
        echo
        echo "waiting for health..."
        sleep 15
        "$0" status
        ;;

    pull)
        require_env
        # The published images are what a deployment runs. `--no-build` makes
        # sure a stale local build is not silently used instead.
        docker compose --env-file .env pull
        docker compose --env-file .env up -d --no-build
        echo
        sleep 15
        "$0" status
        ;;

    down)
        require_env
        docker compose --env-file .env down
        ;;

    destroy)
        require_env
        echo "This deletes every database of every implementation."
        read -r -p "Type 'destroy' to continue: " confirmation
        if [ "$confirmation" != "destroy" ]; then
            echo "aborted"
            exit 1
        fi
        docker compose --env-file .env down -v
        ;;

    status)
        printf '%-10s %-8s %s\n' implementation port health
        for target in "${TARGETS[@]}"; do
            port="${PORTS[$target]}"
            health=$(curl --silent --max-time 5 "http://localhost:$port/health" 2>/dev/null || echo "unreachable")
            printf '%-10s %-8s %s\n' "$target" "$port" "$health"
        done
        ;;

    logs)
        target="${1:-}"
        [ -n "$target" ] || usage
        docker compose --env-file .env logs -f "${SERVICES[$target]}"
        ;;

    conformance)
        require_env
        admin_key=$(grep -E '^ADMIN_API_KEY=' .env | cut -d= -f2-)
        for target in "${TARGETS[@]}"; do
            echo "=== $target ==="
            AUTH_CORE_BASE_URL="http://localhost:${PORTS[$target]}" \
            AUTH_CORE_ADMIN_KEY="$admin_key" \
                python -m tests.conformance_runner
        done
        ;;

    loadtest)
        require_env
        # The staircase in the locustfile drives the run, so no -u/-r/-t flags
        # are passed. AUTH_CORE_STAGES overrides the staircase.
        docker compose --env-file .env --profile loadtest run --rm locust \
            --headless --only-summary
        ;;

    benchmark)
        require_env
        # The full benchmark: dataset, equivalence gate, staircase, CSV export.
        # `parallel` loads all three at once, `sequential` one at a time.
        mode="${1:-parallel}"
        bash loadtest/run_benchmark.sh "$mode"
        ;;

    loadtest-ui)
        require_env
        docker compose --env-file .env --profile loadtest up -d locust
        echo "Locust UI: http://localhost:${LOCUST_PORT:-8089}"
        ;;

    *)
        usage
        ;;
esac
