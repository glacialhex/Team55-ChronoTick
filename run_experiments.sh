#!/usr/bin/env bash
# Run every ChronoTick scenario 5 times (50 commands each) on Linux with netem.
# Runs 1 and 2 of each scenario are captured with tcpdump (UDP port 39555).
# Usage: ./run_experiments.sh [--quick] [--with-stress] [--phase3] [--phase1] [--sweep] [--no-last-chance]
#   --quick        5 commands per run (smoke test, a few minutes)
#   --with-stress  also run the extra scenario: delay 150ms 100ms loss 5% 10%, 300 ms lead
#   --phase3       stress plus the long loss burst, asymmetric delay and clock drift scenarios
#   --phase1       only the Phase 1 code, under every netem scenario, into <results>/phase1/
#   --no-last-chance  only the stress scenario without the last-chance resend, into
#                     <results>/no-last-chance/
#   --sweep        only the jitter sweep (40 ms delay, 0 to 40 ms jitter), into <results>/sweep/
# Results go to results/<timestamp>-seed<seed>/<scenario>/ ; set OUT to choose another folder.
set -euo pipefail
cd "$(dirname "$0")"

COMMANDS=50
RUNS=5
MODE=current
SCENARIOS="baseline delay jitter loss"
for arg in "$@"; do
    case "$arg" in
        --quick) COMMANDS=5 ;;
        --with-stress) SCENARIOS="$SCENARIOS stress" ;;
        --phase3) SCENARIOS="$SCENARIOS burst stress asymmetric drift" ;;
        --phase1) MODE=phase1; SCENARIOS="baseline delay jitter loss burst stress asymmetric" ;;
        --no-last-chance) MODE=no-last-chance; SCENARIOS="stress" ;;
        --sweep) MODE=sweep; SCENARIOS="sweep-00 sweep-05 sweep-10 sweep-20 sweep-30 sweep-40" ;;
        *) echo "unknown option $arg" >&2; exit 2 ;;
    esac
done

export SEED=${SEED:-361}
OUT=${OUT:-results/$(date +%Y%m%d-%H%M)-seed$SEED}

chmod +x netem/*.sh run_experiment.sh
sudo -v   # ask for the sudo password once, before the long run
mkdir -p "$OUT"
{ echo "date: $(date -Is)"; echo "os: $(. /etc/os-release; echo "$PRETTY_NAME")";
  echo "kernel: $(uname -r)"; echo "cpus: $(nproc)"; python3 --version; tc -V;
  tcpdump --version 2>&1 | head -1;
  python3 -c "import pandas, matplotlib; print('pandas', pandas.__version__, 'matplotlib', matplotlib.__version__)" \
      2>/dev/null || echo "pandas and matplotlib: not installed";
  echo "seed: $SEED"; echo "commands per run: $COMMANDS"; } | tee "$OUT/environment-$MODE.txt"

for S in $SCENARIOS; do
    case "$MODE" in
        current) ./run_experiment.sh "$S" "$RUNS" "$COMMANDS" "$OUT/$S" ;;
        phase1)  CAPTURED=0 ./run_experiment.sh "$S" "$RUNS" "$COMMANDS" "$OUT/phase1/$S" --phase1 ;;
        no-last-chance)
                 ./run_experiment.sh "$S" "$RUNS" "$COMMANDS" "$OUT/no-last-chance/$S" --no-last-chance ;;
        sweep)   CAPTURED=0 ./run_experiment.sh "$S" "$RUNS" "$COMMANDS" "$OUT/sweep/$S" ;;
    esac
done

echo "Done. Results in $OUT"
echo "Next: python3 analyze.py $OUT && python3 compare.py $OUT"
