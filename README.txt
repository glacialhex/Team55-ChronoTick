ChronoTick
Team 55
CSE361 Project 3, Phase 2 (Milestone 2)

ChronoTick sends the same future deadline to several UDP clients. Each
client translates it to its local clock and records a marker when due.
Version 2 of the protocol adds periodic clock synchronisation with a
filtered offset, acknowledgement and retransmission of commands, and
explicit handling of duplicate and late commands. The protocol is
described in docs/Mini-RFC.md and the results in docs/Report.md.

Requirements

Python 3.8 or later. server.py, client.py and experiment.py only use the
Python standard library. analyze.py needs pandas and matplotlib:

    python3 -m pip install -r requirements.txt

The experiments need Linux with iproute2 (tc), tcpdump and sudo rights
for netem. Run them from the repository root.

Environment used for the evidence

    Ubuntu 26.04.1 LTS on WSL2, kernel 6.18.58.1-microsoft-standard-WSL2
    Python 3.14.4, tc from iproute2-6.19.0 (libbpf 1.6.3), tcpdump 4.99.6

Run one exchange

In terminal 1:
    python3 server.py --clients 1 --commands 1

In terminal 2:
    python3 client.py --id 1 --commands 1

Start the client while the server is waiting for INIT. The server listens
on 127.0.0.1:39555 by default. If the port is in use, give both commands
the same unused --port. The server and client exit after the exchange.

New options in Phase 2

    client.py --skew-ms N        Add N ms to the client clock (testing only).
    server.py --warmup-ms N      Sync period before the first DATA (default 1500).
    server.py --confirm-wait-ms N
                                 Wait after the target for confirmations
                                 (default 300).
    server.py --gap-ms N         Pause between commands (default 200).
    server.py --max-attempts N   DATA attempts per client (default 5).

Run all experiments (Linux)

    ./run_experiments.sh

Add --with-stress to also run the stress scenario (300 ms lead), or
--quick for a 5-command smoke test. Results are written to
results/<timestamp>/ and are copied to evidence/phase2/ afterwards.

This applies each netem scenario to lo, runs experiment.py 5 times with
50 commands and a 350 ms lead, captures runs 1 and 2 on UDP port 39555,
and clears netem at the end, also on errors. Clients use clock skews of
+40, -25, +10 and -60 ms. To run one scenario by hand:

    ./netem/apply.sh jitter
    python3 experiment.py --scenario jitter --runs 5 --commands 50 --lead-ms 350 --out results/jitter
    ./netem/clear.sh

netem commands

    baseline   none
    delay      sudo tc qdisc add dev lo root netem delay 50ms seed 361
    jitter     sudo tc qdisc add dev lo root netem delay 40ms 20ms seed 361
    loss       sudo tc qdisc add dev lo root netem loss 5% 10% seed 361
    stress     sudo tc qdisc add dev lo root netem delay 150ms 100ms loss 5% 10% seed 361
    clear      sudo tc qdisc del dev lo root

"loss 5% 10%" is 5% loss with 10% correlation, which gives bursts. On lo
the delay applies to each direction, so the RTT is about twice the delay.

netem/apply.sh adds seed 361 so the random pattern is repeatable, and
says so if the installed tc has no seed option. The evidence was
recorded with seed 361.

Analyse the results

    python3 analyze.py evidence/phase2

This writes evidence/phase2/results_table.csv, results_table.md,
runs_table.csv and the plots in evidence/phase2/plots/. Every table and
plot in the report comes from this command.

Included evidence

    evidence/phase2/<scenario>/        Phase 2 runs: logs, CSVs, summary.csv
    evidence/phase2/<scenario>/*.pcap  Captures of runs 1 and 2
    evidence/phase2/plots/             Plots produced by analyze.py
    evidence/phase2/SreenShots/        Wireshark screenshots used in the report
    evidence/baseline/, evidence/captures/, evidence/screenshots/
                                       Phase 1 baseline evidence

Wireshark display filter for ChronoTick packets:

    udp.port == 39555 && udp.payload[0:2] == 43:54

Byte 3 of the UDP payload is the message type: 01 INIT, 02 INIT_ACK,
03 DATA, 04 ACTION_CONFIRM, 05 SYNC_REQ, 06 SYNC_RESP, 07 DATA_ACK. The
last byte of a DATA payload is the attempt number. The last byte of a
DATA_ACK payload is its status: 00 accepted, 01 duplicate, 02 late.

Phase 1 baseline

experiment.py replaces the Phase 1 runner baseline.py. All five Phase 1 loopback runs passed on macOS arm64. The largest client
spread was 4.704 ms. The PNGs in evidence/screenshots/ show Phase 1
baseline run 1 in Wireshark.

Phase 1 demo video

https://drive.google.com/file/d/1P0D44kg9awJAmOflMRMGqc1AmAGBbu7s/view?usp=sharing
