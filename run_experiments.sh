#!/usr/bin/env bash
# Run every ChronoTick scenario 5 times (50 commands each) on Linux with netem.
# Runs 1 and 2 of each scenario are captured with tcpdump (UDP port 39555).
# Usage: ./run_experiments.sh [--quick] [--with-stress]
#   --quick        5 commands per run (smoke test, a few minutes)
#   --with-stress  also run the extra scenario: delay 150ms 100ms loss 5% 10%, 300 ms lead
# Results go to results/<timestamp>/<scenario>/ ; copy them to evidence/phase2/ afterwards.
set -euo pipefail
cd "$(dirname "$0")"

COMMANDS=50
STRESS=0
for arg in "$@"; do
    case "$arg" in
        --quick) COMMANDS=5 ;;
        --with-stress) STRESS=1 ;;
        *) echo "unknown option $arg" >&2; exit 2 ;;
    esac
done

PORT=39555
OUT=results/$(date +%Y%m%d-%H%M)
SCENARIOS="baseline delay jitter loss"
[ "$STRESS" = 1 ] && SCENARIOS="$SCENARIOS stress"

# Always remove netem on exit, also after an error or Ctrl+C.
TCPDUMP=""
cleanup() {
    [ -n "$TCPDUMP" ] && sudo kill "$TCPDUMP" 2>/dev/null || true
    ./netem/clear.sh >/dev/null 2>&1 || true
}
trap cleanup EXIT

chmod +x netem/*.sh
sudo -v   # ask for the sudo password once, before the long run
mkdir -p "$OUT"
{ echo "date: $(date -Is)"; echo "os: $(. /etc/os-release; echo "$PRETTY_NAME")";
  echo "kernel: $(uname -r)"; python3 --version; tc -V; tcpdump --version 2>&1 | head -1;
  echo "commands per run: $COMMANDS"; } | tee "$OUT/environment.txt"

for S in $SCENARIOS; do
    LEAD=350
    [ "$S" = stress ] && LEAD=300
    mkdir -p "$OUT/$S"
    ./netem/apply.sh "$S" | tee "$OUT/$S/netem.txt"
    for R in 1 2; do   # runs 1 and 2 are captured as pcap
        sudo tcpdump -U -i lo -w "$OUT/$S/run-0$R.pcap" udp port $PORT 2>/dev/null &
        TCPDUMP=$!
        sleep 1
        python3 experiment.py --scenario "$S" --run "$R" --commands "$COMMANDS" \
            --lead-ms "$LEAD" --port $PORT --out "$OUT/$S"
        sleep 1
        sudo kill "$TCPDUMP" 2>/dev/null || true
        wait "$TCPDUMP" 2>/dev/null || true
        TCPDUMP=""
        sudo chown "$(id -u):$(id -g)" "$OUT/$S/run-0$R.pcap"
    done
    for R in 3 4 5; do
        python3 experiment.py --scenario "$S" --run "$R" --commands "$COMMANDS" \
            --lead-ms "$LEAD" --out "$OUT/$S"
    done
    ./netem/clear.sh
done

echo "Done. Results in $OUT"
echo "Next: cp -r $OUT evidence/phase2 && python3 analyze.py evidence/phase2"
