ChronoTick
Team 55
CSE361 Project 3 (CDDAP), Phase 3 (final version)

ChronoTick sends the same future deadline to several UDP clients. Each
client translates it to its local clock and records a marker when due.
Version 2 of the protocol adds periodic clock synchronisation with a
filtered offset, acknowledgement and retransmission of commands, and
explicit handling of duplicate and late commands. Phase 3 adds a last-chance
resend before the deadline, a more precise wake-up, tests with asymmetric
delay and clock drift, and a comparison with the Phase 1 prototype.

Documents

    Mini-RFC.pdf                    Final Mini-RFC, protocol version 2
    Technical_Report.pdf            Technical report of the whole project
    ChronoTick_Presentation.pptx    Slides with speaker notes
    Proposal.pdf                    Phase 1 proposal
    docs/mini-rfc/, docs/report/    LaTeX sources of the two PDFs
    docs/Mini-RFC.md, docs/Report.md
                                    Milestone 2 versions, kept for reference

Requirements

Python 3.8 or later on Linux, macOS or Windows. server.py, client.py and
experiment.py only use the Python standard library. analyze.py and
compare.py need pandas and matplotlib:

    python3 -m pip install -r requirements.txt

The netem experiments need Linux with iproute2 (tc), tcpdump and sudo
rights. Run them from the repository root. On Windows, run the programs
directly as shown below, and use WSL2 for the netem scripts or Clumsy to
add delay and loss by hand. The checks in GitHub Actions run a server and
four clients on Linux and on Windows for every pull request.

Environment used for the evidence

Phase 2 (evidence/phase2/):
    Ubuntu 26.04.1 LTS on WSL2, kernel 6.18.58.1-microsoft-standard-WSL2
    Python 3.14.4, tc from iproute2-6.19.0 (libbpf 1.6.3), tcpdump 4.99.6

Phase 3 (evidence/phase3/):
    GitHub-hosted runner, 4 virtual CPUs, Ubuntu 26.04.1 LTS, kernel 7.0
    (7.0.0-1024-azure; 7.0.0-1021-aws for the jitter sweep)
    Python 3.14.4, tc from iproute2-6.19.0 (libbpf 1.6.3), tcpdump 4.99.6,
    pandas 3.1.2, matplotlib 3.11.2
    The environment-*.txt files hold the full record of each set of runs.

Run one exchange

In terminal 1:
    python3 server.py --clients 1 --commands 1

In terminal 2:
    python3 client.py --id 1 --commands 1

Start the client while the server is waiting for INIT. The server listens
on 127.0.0.1:39555 by default. If the port is in use, give both commands
the same unused --port. The server and client exit after the exchange.

Options

    client.py --skew-ms N        Add N ms to the client clock (testing only).
    client.py --drift-ppm N      Make the client clock run N microseconds per
                                 second too fast (testing only).
    server.py --warmup-ms N      Sync period before the first DATA (default 1500).
    server.py --confirm-wait-ms N
                                 Wait after the target for confirmations
                                 (default 300).
    server.py --gap-ms N         Pause between commands (default 200).
    server.py --max-attempts N   DATA attempts per client (default 5).
    server.py --no-last-chance   Switch off the resend before the deadline, to
                                 measure its effect.

Run one test (Linux)

    ./run_experiment.sh jitter            one run of 50 commands
    ./run_experiment.sh jitter 5 50       five runs of 50 commands

This applies the netem profile, starts the server and four clients,
captures the packets and removes netem at the end, also on errors.

Run all experiments (Linux)

    OUT=results/final ./run_experiments.sh --phase3
    OUT=results/final ./run_experiments.sh --phase1
    OUT=results/final ./run_experiments.sh --sweep
    OUT=results/final ./run_experiments.sh --no-last-chance

The first command runs baseline, delay, jitter, loss, burst, stress,
asymmetric and drift (about 35 minutes). The second runs the Phase 1
prototype under the same netem profiles, the third repeats the jitter
scenario with 0 to 40 ms of jitter, and the fourth repeats stress without
the last-chance resend. Without OUT, the results go to a new folder
results/<date>-seed361/. Add --quick for a 5-command smoke test.

Each scenario has 5 runs of 50 commands with a 350 ms lead (300 ms in
stress) and clock skews of +40, -25, +10 and -60 ms. Runs 1 and 2 are
captured on UDP port 39555. In drift, the client clocks also run +100,
-100, +50 and -50 ppm fast.

The same experiments can be started on GitHub: Actions, experiments, Run
workflow. The results are attached to the run as artifacts.

netem commands

    baseline   none
    delay      sudo tc qdisc add dev lo root netem delay 50ms seed 361
    jitter     sudo tc qdisc add dev lo root netem delay 40ms 20ms seed 361
    loss       sudo tc qdisc add dev lo root netem loss 5% 10% seed 361
    burst      sudo tc qdisc add dev lo root netem loss gemodel 1.32% 25% seed 361
    stress     sudo tc qdisc add dev lo root netem delay 150ms 100ms loss 5% 10% seed 361
    sweep-NN   sudo tc qdisc add dev lo root netem delay 40ms NNms seed 361
    drift      none
    clear      sudo tc qdisc del dev lo root

    asymmetric (20 ms to the server, 40 ms to the clients)
        sudo tc qdisc add dev lo root handle 1: prio bands 3 priomap 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0
        sudo tc qdisc add dev lo parent 1:2 handle 20: netem delay 20ms
        sudo tc qdisc add dev lo parent 1:3 handle 30: netem delay 40ms
        sudo tc filter add dev lo parent 1: protocol ip u32 match ip protocol 17 0xff match ip dport 39555 0xffff flowid 1:2
        sudo tc filter add dev lo parent 1: protocol ip u32 match ip protocol 17 0xff match ip sport 39555 0xffff flowid 1:3

"loss 5% 10%" is 5% loss with 10% correlation. netem's correlated
generator really drops only about 1.1% of the packets with it (see
packet_loss_percent in details_table.csv), so burst was added: 5% loss in
bursts of 4 packets on average. On lo the delay applies to each direction,
so the RTT is about twice the delay.

netem/apply.sh adds seed 361 so the random pattern is repeatable, and
says so if the installed tc has no seed option. The evidence was
recorded with seed 361.

Analyse the results

    python3 analyze.py evidence/phase3
    python3 compare.py evidence/phase3

analyze.py writes results_table.csv, results_table.md, runs_table.csv and
the general plots. compare.py writes strategies_table, phase1_table,
details_table, sweep_table and the comparison plots. Every measured table
and plot in the report comes from these two commands.

Included evidence

    evidence/phase3/<scenario>/        Final runs: logs, CSVs, summary.csv
    evidence/phase3/<scenario>/*.pcap  Captures of runs 1 and 2
    evidence/phase3/phase1/            Phase 1 prototype under the same netem
    evidence/phase3/sweep/             Jitter sweep, 0 to 40 ms (CSVs only)
    evidence/phase3/no-last-chance/    Stress without the last-chance resend
    evidence/phase3/milestone2/        Milestone 2 code (commit ca72e0d) on the
                                       same kind of machine
    evidence/phase3/plots/             Plots used in the report
    evidence/phase2/                   Milestone 2 runs, captures and plots
    evidence/baseline/, evidence/captures/, evidence/screenshots/
                                       Phase 1 baseline evidence

Wireshark display filter for ChronoTick packets:

    udp.port == 39555 && udp.payload[0:2] == 43:54

Byte 3 of the UDP payload is the message type: 01 INIT, 02 INIT_ACK,
03 DATA, 04 ACTION_CONFIRM, 05 SYNC_REQ, 06 SYNC_RESP, 07 DATA_ACK. The
last byte of a DATA payload is the attempt number. The last byte of a
DATA_ACK payload is its status: 00 accepted, 01 duplicate, 02 late.

Phase 1 baseline

phase1/ holds the Phase 1 prototype. python3 phase1/baseline.py repeats its
original loopback test. All five Phase 1 runs passed on macOS arm64, with a
largest client spread of 4.704 ms.

Phase 1 demo video

https://drive.google.com/file/d/1P0D44kg9awJAmOflMRMGqc1AmAGBbu7s/view?usp=sharing
