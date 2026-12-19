#!/usr/bin/env bash
# Remove any netem profile from the loopback interface.
IF=${IF:-lo}
sudo tc qdisc del dev "$IF" root 2>/dev/null || true
tc qdisc show dev "$IF"
