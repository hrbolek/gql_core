#!/usr/bin/env bash
#
# Run the auth_core benchmark and export the statistics.
#
# Two modes, one container, one compose file:
#
#   parallel    all three implementations loaded at the same time, one Locust
#               run, one CSV. Use it when the host has enough CPU for three
#               services to compete fairly.
#
#   sequential  one implementation at a time, identical parameters, one Locust
#               run and one CSV per implementation. Use it when three services
#               competing for the same CPU would distort the result.
#
# Usage:
#
#   ./loadtest/run_benchmark.sh                 # parallel, default staircase
#   ./loadtest/run_benchmark.sh sequential
#   MODE=sequential ./loadtest/run_benchmark.sh
#
# Environment (all optional, passed through to the locustfile):
#
#   AUTH_CORE_SEED          seed of the data generator
#   AUTH_CORE_ITEMS         number of items
#   AUTH_CORE_SUBJECTS      number of subjects
#   AUTH_CORE_CONTAINERS    number of containers
#   AUTH_CORE_BATCH_SIZE    items per authorization batch
#   AUTH_CORE_PAIR_COUNT    pairs per pairs request
#   AUTH_CORE_TIMEOUT       timeout of one measured request, seconds
#   AUTH_CORE_STAGES        staircase, users:seconds, users per implementation
#
# Results land in loadtest/results/<timestamp>/:
#
#   parallel_stats.csv              one row per request name, all implementations
#   parallel_stats_history.csv      per-second samples, for the per-stage view
#   sequential_<impl>_stats.csv     one file per implementation
#   summary.txt                     the comparison table
#
# The warm-up stage is excluded from the comparison: the summary reads the
# per-stage history, not the aggregate, so JIT and connection-pool effects do not
# end up in the numbers.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

MODE="${1:-${MODE:-parallel}}"
if [ "$MODE" != "parallel" ] && [ "$MODE" != "sequential" ]; then
    echo "error: mode must be 'parallel' or 'sequential', got '$MODE'" >&2
    exit 1
fi

if [ ! -f .env ]; then
    echo "error: .env is missing. Copy .env.example and edit the secrets." >&2
    exit 1
fi

STAMP="$(date +%Y%m%d-%H%M%S)"
RESULTS="$ROOT/loadtest/results/$STAMP"
mkdir -p "$RESULTS"

# The compose file reads the secrets from .env; the benchmark reads them from the
# environment of the container. Only the secrets are taken from .env: the
# benchmark parameters come from the caller's environment, so an explicit
# AUTH_CORE_ITEMS on the command line is not silently overridden by a stale
# value in the file.
if [ -f .env ]; then
    while IFS='=' read -r key value; do
        case "$key" in
            POSTGRES_PASSWORD|POSTGRES_USER|POSTGRES_DB|ADMIN_API_KEY)
                export "$key=$value"
                ;;
        esac
    done < .env
fi

export AUTH_CORE_MODE="$MODE"

echo "mode=$MODE results=$RESULTS"
echo "settings: seed=${AUTH_CORE_SEED:-default} items=${AUTH_CORE_ITEMS:-default} \
subjects=${AUTH_CORE_SUBJECTS:-default} containers=${AUTH_CORE_CONTAINERS:-default} \
batch=${AUTH_CORE_BATCH_SIZE:-default} stages=${AUTH_CORE_STAGES:-default}"
echo

# The benchmark container joins the implementation networks. `docker compose run`
# recreates those networks when the stack was started by a different compose
# invocation, which leaves the services on the old network and the benchmark
# unable to reach them. Bringing the stack up first makes the networks match.
echo "ensuring the stack is up..."
docker compose --env-file .env up -d

for port in 8001 8002 8003; do
    for attempt in $(seq 1 60); do
        if curl --silent --fail "http://localhost:$port/health" >/dev/null 2>&1; then
            break
        fi
        if [ "$attempt" -eq 60 ]; then
            echo "error: port $port did not become healthy" >&2
            exit 1
        fi
        sleep 2
    done
done
echo "stack healthy"
echo

# One Locust run. `$1` is the CSV base name, `$2` is the user class (empty for
# all classes), the rest are extra `-e` pairs.
run_locust() {
    local csv_name="$1"
    local user_class="$2"
    shift 2
    # Locust appends to an existing CSV. A stale file from an earlier run would
    # silently merge two runs into one table, so the target files are removed
    # first.
    rm -f "$RESULTS/$csv_name"_*.csv

    # The benchmark parameters are passed explicitly, but only when they are set.
    # `docker compose run -e NAME=` would override the compose file's value with
    # an empty string, and the locustfile would then fall back to its default —
    # silently running a different dataset than the one asked for.
    local overrides=()
    [ -n "${AUTH_CORE_SEED:-}" ] && overrides+=(-e "AUTH_CORE_SEED=$AUTH_CORE_SEED")
    [ -n "${AUTH_CORE_ITEMS:-}" ] && overrides+=(-e "AUTH_CORE_ITEMS=$AUTH_CORE_ITEMS")
    [ -n "${AUTH_CORE_SUBJECTS:-}" ] && overrides+=(-e "AUTH_CORE_SUBJECTS=$AUTH_CORE_SUBJECTS")
    [ -n "${AUTH_CORE_CONTAINERS:-}" ] && overrides+=(-e "AUTH_CORE_CONTAINERS=$AUTH_CORE_CONTAINERS")
    [ -n "${AUTH_CORE_BATCH_SIZE:-}" ] && overrides+=(-e "AUTH_CORE_BATCH_SIZE=$AUTH_CORE_BATCH_SIZE")
    [ -n "${AUTH_CORE_PAIR_COUNT:-}" ] && overrides+=(-e "AUTH_CORE_PAIR_COUNT=$AUTH_CORE_PAIR_COUNT")
    [ -n "${AUTH_CORE_TIMEOUT:-}" ] && overrides+=(-e "AUTH_CORE_TIMEOUT=$AUTH_CORE_TIMEOUT")
    [ -n "${AUTH_CORE_STAGES:-}" ] && overrides+=(-e "AUTH_CORE_STAGES=$AUTH_CORE_STAGES")

    # The user class is a positional argument of Locust, not of `docker compose
    # run`, so it goes after the image name.
    local classes=()
    if [ -n "$user_class" ]; then
        classes=("$user_class")
    fi

    docker compose --env-file .env --profile loadtest run --rm \
        -v "$RESULTS:/results" \
        -e AUTH_CORE_MODE="$MODE" \
        "${overrides[@]}" \
        "$@" \
        locust --headless --only-summary \
        --csv "/results/$csv_name" \
        "${classes[@]}"
}

case "$MODE" in
    parallel)
        # All three user classes are active. The shape multiplies the staircase
        # by three, so each implementation gets the intended user count.
        run_locust "parallel" "" -e AUTH_CORE_IMPLEMENTATIONS=3
        ;;

    sequential)
        # One implementation at a time. The user class is passed to Locust, so
        # the run is restricted to one class and the shape multiplies the
        # staircase by one.
        run_locust "sequential_python" "PythonUser" -e AUTH_CORE_IMPLEMENTATIONS=1
        run_locust "sequential_dotnet" "DotnetUser" -e AUTH_CORE_IMPLEMENTATIONS=1
        run_locust "sequential_rust" "RustUser" -e AUTH_CORE_IMPLEMENTATIONS=1
        ;;
esac

echo
echo "results: $RESULTS"

# The summary is a separate step so a failed run still leaves the raw CSVs.
python3 "$ROOT/loadtest/summarize.py" "$RESULTS" || true
