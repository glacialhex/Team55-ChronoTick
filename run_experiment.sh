#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

SCENARIO=${1:?usage: ./run_experiment.sh SCENARIO [RUNS] [COMMANDS] [OUT] [--phase1]}
RUNS=${2:-1}
COMMANDS=${3:-50}
export SEED=${SEED:-361} PORT=${PORT:-39555}
OUT=${4:-results/$(date +%Y%m%d-%H%M)-seed$SEED/$SCENARIO}
CAPTURED=${CAPTURED:-2}
LEAD=350
[ "$SCENARIO" = stress ] && LEAD=300

TCPDUMP=""
cleanup() {
    [ -n "$TCPDUMP" ] && sudo kill "$TCPDUMP" 2>/dev/null || true
    ./netem/clear.sh >/dev/null 2>&1 || true
}
trap cleanup EXIT

mkdir -p "$OUT"
./netem/apply.sh "$SCENARIO" | tee "$OUT/netem.txt"
for R in $(seq 1 "$RUNS"); do
    if [ "$R" -le "$CAPTURED" ]; then
        sudo tcpdump -U -i lo -w "$OUT/run-0$R.pcap" udp port "$PORT" 2>/dev/null &
        TCPDUMP=$!
        sleep 1
    fi
    python3 experiment.py --scenario "$SCENARIO" --run "$R" --commands "$COMMANDS" \
        --lead-ms "$LEAD" --port "$PORT" --out "$OUT" "${@:5}"
    if [ -n "$TCPDUMP" ]; then
        sleep 1
        sudo kill "$TCPDUMP" 2>/dev/null || true
        wait "$TCPDUMP" 2>/dev/null || true
        TCPDUMP=""
        sudo chown "$(id -u):$(id -g)" "$OUT/run-0$R.pcap"
    fi
done
