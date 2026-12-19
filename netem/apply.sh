#!/usr/bin/env bash
# Usage: netem/apply.sh <baseline|delay|jitter|loss|stress>
# Applies the netem profile of one scenario to the loopback interface (needs sudo).
IF=${IF:-lo}
SEED=${SEED:-361}

sudo tc qdisc del dev "$IF" root 2>/dev/null || true

# Add a netem qdisc. The "seed" option makes the random loss/jitter pattern repeatable; older
# iproute2 versions do not know it, so fall back to no seed and say so.
netem() {
    if sudo tc qdisc add dev "$IF" root netem "$@" seed "$SEED" 2>/dev/null; then
        echo "netem: $* seed $SEED"
    else
        sudo tc qdisc add dev "$IF" root netem "$@"
        echo "netem: $* (this tc has no seed option: pattern is NOT seeded)"
    fi
}

case "$1" in
    baseline) echo "netem: none" ;;
    delay)    netem delay 50ms ;;
    jitter)   netem delay 40ms 20ms ;;
    loss)     netem loss 5% 10% ;;
    stress)   netem delay 150ms 100ms loss 5% 10% ;;
    *) echo "usage: $0 baseline|delay|jitter|loss|stress" >&2; exit 2 ;;
esac
tc qdisc show dev "$IF"
