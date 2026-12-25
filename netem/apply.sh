#!/usr/bin/env bash
# Usage: netem/apply.sh <baseline|delay|jitter|loss|burst|stress|asymmetric|drift|sweep-NN>
# Applies the netem profile of one scenario to the loopback interface (needs sudo).
IF=${IF:-lo}
SEED=${SEED:-361}
PORT=${PORT:-39555}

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

asymmetric() {
    sudo tc qdisc add dev "$IF" root handle 1: prio bands 3 priomap 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0
    sudo tc qdisc add dev "$IF" parent 1:2 handle 20: netem delay "$1"
    sudo tc qdisc add dev "$IF" parent 1:3 handle 30: netem delay "$2"
    sudo tc filter add dev "$IF" parent 1: protocol ip u32 \
        match ip protocol 17 0xff match ip dport "$PORT" 0xffff flowid 1:2
    sudo tc filter add dev "$IF" parent 1: protocol ip u32 \
        match ip protocol 17 0xff match ip sport "$PORT" 0xffff flowid 1:3
    echo "netem: delay $1 to the server, delay $2 to the clients (UDP port $PORT)"
}

case "$1" in
    baseline|drift) echo "netem: none" ;;
    delay)    netem delay 50ms ;;
    jitter)   netem delay 40ms 20ms ;;
    loss)     netem loss 5% 10% ;;
    burst)    netem loss gemodel 1.32% 25% ;;
    stress)   netem delay 150ms 100ms loss 5% 10% ;;
    asymmetric) asymmetric 20ms 40ms ;;
    sweep-*)  netem delay 40ms "${1#sweep-}ms" ;;
    *) echo "usage: $0 baseline|delay|jitter|loss|burst|stress|asymmetric|drift|sweep-NN" >&2; exit 2 ;;
esac
tc qdisc show dev "$IF"
