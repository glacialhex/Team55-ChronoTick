ChronoTick
Team 55
CSE361 Project 3, Phase 1

ChronoTick sends the same future deadline to several UDP clients. Each
client translates it to its local clock and records a marker when due.

Requirements

Python 3.8 or later. Everything used by the prototype is in the Python
standard library. Open a terminal in the extracted folder. On Windows,
use py -3 in place of python3 if the Python launcher is installed.

Run one exchange

In terminal 1:
    python3 server.py --clients 1 --commands 1

In terminal 2:
    python3 client.py --id 1 --commands 1

Start the client while the server is waiting for INIT. The server listens
on 127.0.0.1:39555 by default. If the port is in use, give both commands
the same unused --port. The server and client exit after the exchange.

INIT and INIT_ACK provide the clock sample. DATA sends a deadline 350 ms
ahead. The client logs marker and returns ACTION_CONFIRM. The server logs
confirmation and result. Packet records show the message kind, sequence,
peer, byte count and timestamps. Timestamps ending in _us are monotonic
microseconds. They are not times of day.

Run the four-client baseline

    python3 baseline.py --runs 5 --out baseline-local

Each run starts one server and four clients on 127.0.0.1. It schedules 50
commands with a 350 ms lead and no added impairment. Use a new --out
folder each time. The runner uses an available UDP port by default. For a
short demo, use:

    python3 baseline.py --commands 5 --out demo-baseline

A run passes when all four clients confirm every command, no deadline
miss is logged, the largest client spread is at most 5 ms and no
confirmed execution is more than 15 ms from its target. Client spread is
the difference between the earliest and latest estimated execution
times for the same sequence. The 15 ms check is measured against the
server target.

Included evidence

    evidence/baseline/environment.json  Platform and Python version
    evidence/baseline/summary.csv        Five baseline trials
    evidence/baseline/run-*/             Packet logs and timing CSVs
    evidence/captures/                   Packet traces for runs 1 and 2

All five included loopback runs passed on macOS arm64. The largest
client spread was 4.704 ms and the largest absolute target error was
4.704 ms. The four processes share the machine clock, so these results
measure local packet exchange and scheduling.

Open either capture in Wireshark. To select the prototype's packets,
use the display filter below. Type values in byte 3 of the UDP payload
are 01 for INIT, 02 for INIT_ACK, 03 for DATA and 04 for ACTION_CONFIRM.

    udp.port == 39555 && udp.payload[0:2] == 43:54

The PNGs in evidence/screenshots/ show baseline run 1 in Wireshark.
init-handshake.png shows frames 1-8, the four INIT and INIT_ACK pairs.
data-and-confirm.png shows DATA in frames 9-12 and ACTION_CONFIRM
in frames 13-16. Frames 9 and 15 belong to the same client on port
56531 and both carry sequence 1.

Demo video

https://drive.google.com/file/d/1P0D44kg9awJAmOflMRMGqc1AmAGBbu7s/view?usp=sharing
