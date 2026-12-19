---
title: "ChronoTick Mini-RFC"
subtitle: "Project 3, Phase 2 (Milestone 2)"
---

CSE361 Computer Networks, Fall 2026. Team 55.

| Team member | Student ID |
|---|---|
| Ahmed Salah Sayed | 20P5863 |
| Shahd Ali Babiker Hassan | 23p0436 |
| Sarah Emad Abdelmnaem | 2500298 |
| Yousef Mohamed Mahmoud Helmy Ismail | 20P7954 |

# 1. Introduction

ChronoTick carries time-tagged marker commands between a coordinator and a group of clients. The coordinator's monotonic clock supplies the time reference. A client estimates the difference from that reference, then schedules a marker on its own clock. The monotonic values are microseconds since a platform-defined origin.

The prototype uses IPv4 UDP and a maximum application datagram of 256 bytes. The coordinator starts with a known client count and keeps one command outstanding at a time. Supported leads are 300 to 1000 ms, and the experiments use a 350 ms lead with four clients.

Phase 1 took one clock sample at startup, had no retransmission and stopped on the first lost confirmation. Version 2 of the protocol keeps the same header and adds periodic clock synchronisation with a filtered offset, acknowledgement and retransmission of commands, and explicit handling of duplicate and late commands. It is evaluated on Linux loopback under four netem scenarios.

## Design differences

MQTT-SN routes messages by topic. ChronoTick sends directly to registered UDP endpoints and makes the deadline part of the wire format. Receivers convert that deadline into their own clock domain and record when they actually execute.

**Scheduling horizon.** INIT advertises the longest interval a client will hold a pending command. The coordinator checks that the selected lead fits, and the client checks the remaining time on arrival. This keeps a deadline that is implausibly far ahead from occupying the local scheduler.

**Arrival margin.** ACTION_CONFIRM carries the difference between the local deadline and the time DATA was received. The coordinator reports it alongside execution error so the experiment shows both how much time the client had and when the marker actually ran.

**Min-RTT offset filter.** A client keeps its last 8 clock samples and uses the average offset of the 4 with the lowest RTT. A sample with a high RTT was probably delayed in one direction more than the other, so its offset is less trustworthy. NTP uses a similar idea, but ChronoTick applies it to a short rolling window so that the estimate follows drift without being pulled by single jittered samples.

**DATA_ACK status codes.** A client acknowledges every DATA copy and says what it did with it: accepted, duplicate, or late. The coordinator can then tell a lost command from a command that arrived after its deadline, and the logs show exactly why a client did not act.

**Never execute late.** A command whose local deadline has already passed on arrival is dropped, acknowledged as late and logged as a deadline miss. A synchronised action that runs late is worse than one that does not run, because it breaks the "same moment" property for the whole group.

# 2. Protocol Architecture

The server acts as the time authority and schedules each marker. A client registers one ID and one UDP endpoint, estimates its clock offset, and waits for DATA. The server sends separate datagrams with an identical DATA deadline to all registered endpoints. In version 2, clients keep exchanging SYNC_REQ and SYNC_RESP with the server for the whole session, and every DATA copy is acknowledged with DATA_ACK.

**Clock estimate.** Let t1 be the client send time, t2 the server receive time, t3 the server send time, and t4 the client receive time. With approximately symmetric path delay, the client estimates the offset of the server relative to itself.

```
RTT = (t4 - t1) - (t3 - t2)
offset = floor(((t2 - t1) + (t3 - t4)) / 2)
local deadline = server deadline - filtered offset
```

The same formula is used for the INIT / INIT_ACK pair and for every SYNC_REQ / SYNC_RESP pair. Each result is one sample. The filtered offset described in section 5 is used to convert deadlines.

The client timestamps receipt before processing the datagram. If the local deadline has passed, it drops DATA and logs a deadline miss. An accepted command keeps its computed local deadline until execution. The marker time goes in the confirmation header.

The server computes marker error as the actual local execution time minus the local deadline in the confirmation. It adds that error to its original deadline to estimate the execution time on the server clock. Execution divergence is the span of these estimates for a single sequence. In the experiments the client clocks are offset on purpose (section 6), so the test harness also computes the true execution time on the server clock and uses it for divergence.

# 3. Message Formats

All integers are unsigned and in network byte order. Offsets start at byte 0. The common header is packed as `!2sBBIQ`. One datagram contains one complete message. Each message type has a fixed body length, and receivers reject a length that does not match the type.

| Offset | Bits | Field | Meaning |
|---|---|---|---|
| 0 | 16 | Magic | ASCII CT (0x43 0x54). |
| 2 | 8 | Version | 2 for this specification. Receivers reject other values. |
| 3 | 8 | Type | 1 INIT, 2 INIT_ACK, 3 DATA, 4 ACTION_CONFIRM, 5 SYNC_REQ, 6 SYNC_RESP, 7 DATA_ACK. |
| 4 | 32 | Sequence | 0 for startup and sync. DATA starts at 1. ACTION_CONFIRM and DATA_ACK echo the DATA sequence. |
| 8 | 64 | Timestamp_us | Sender's monotonic clock. In ACTION_CONFIRM, this is the marker time. In SYNC_REQ it is t1, in SYNC_RESP it is t3. |

| Type | Message | Direction | Body format | Size | Fields by datagram byte offset |
|---|---|---|---|---|---|
| 1 | INIT | C to S | `!HI` | 22 | 16: client ID (16 bits). 18: scheduling horizon (32 bits, microseconds). |
| 2 | INIT_ACK | S to C | `!QQ` | 32 | 16: echoed t1. 24: server receive time t2. The header timestamp is t3. |
| 3 | DATA | S to C | `!BQB` | 26 | 16: action (8 bits, 1 = marker). 17: server deadline (64 bits, microseconds). 25: attempt (8 bits, 1 = first send, 2 or more = resend). |
| 4 | ACTION_CONFIRM | C to S | `!QI` | 28 | 16: local deadline (64 bits). 24: arrival margin (32 bits). Both in microseconds. |
| 5 | SYNC_REQ | C to S | `!H` | 18 | 16: client ID. The header timestamp is t1. |
| 6 | SYNC_RESP | S to C | `!QQ` | 32 | Same layout as INIT_ACK: echoed t1 and t2. The header timestamp is t3. |
| 7 | DATA_ACK | C to S | `!QB` | 25 | 16: client receive time of this DATA copy (64 bits, client clock). 24: status (8 bits): 0 accepted, 1 duplicate, 2 late (deadline miss). |

Changes from version 1: the version byte is 2, DATA gains the attempt byte, and types 5 to 7 are new. INIT, INIT_ACK and ACTION_CONFIRM are unchanged.

**Sample DATA.** Sequence 7 is sent at server time 1,000,000 us as a first attempt. Action 1 is scheduled for 1,350,000 us. The first line is the 16-byte header and the second is the 10-byte body.

```
43 54 02 03 00 00 00 07 00 00 00 00 00 0f 42 40
01 00 00 00 00 00 14 99 70 01
```

A resend of the same command differs only in the header timestamp and the last byte, which becomes 02, 03 and so on.

# 4. Communication Procedures

## 4.1 Session start

1. The server binds its UDP port and waits for INIT from the configured number of clients.
2. Each client sends INIT with a fresh t1. If INIT_ACK does not arrive within 500 ms, it sends INIT again with a new t1, up to 10 attempts, then gives up. An INIT_ACK whose echoed t1 does not match, or that gives a negative RTT, is ignored.
3. The server registers a new client ID and endpoint and replies with INIT_ACK. If an already registered endpoint sends INIT again (its INIT_ACK was lost), the server answers with a new INIT_ACK and keeps the same registration.
4. The INIT / INIT_ACK pair gives the client its first clock sample. The client then sends a burst of 5 SYNC_REQ about 50 ms apart so that the offset filter has enough samples before the first command.
5. After all clients have registered, the server waits for a warm-up period (1500 ms by default) before the first DATA, answering SYNC_REQ throughout.

## 4.2 Normal command cycle

1. The server chooses target = now + lead and sends DATA with attempt 1 to every client, recording the send time per client.
2. The client stamps the receive time, converts the deadline to its own clock with the current filtered offset, and checks it (section 4.4). An accepted command is stored as pending and DATA_ACK with status 0 is returned at once.
3. The server records the DATA_ACK. A first-attempt ACK updates that client's RTT estimate for retransmission.
4. The client keeps serving its event loop while it waits. When a pending command is within 1.5 ms of its local deadline, the client busy-waits until the deadline, records the marker, and sends ACTION_CONFIRM with the marker time, the local deadline and the arrival margin.
5. The server validates each confirmation as in Phase 1 and logs it. It waits until target + 300 ms (configurable), then logs a result for the sequence with the divergence, the number of resends and the list of clients that did not confirm.
6. After a gap of about 200 ms the server starts the next command. The gap leaves room for sync traffic between commands.

## 4.3 Periodic synchronisation

Each client sends SYNC_REQ about every 1000 ms for the whole session, also while it holds a pending command. The server answers immediately with SYNC_RESP before doing any other work, so that t3 - t2 stays small. The client accepts a SYNC_RESP only if its echoed t1 matches an outstanding request, then adds the sample to its filter. A lost SYNC_REQ or SYNC_RESP is not retransmitted; the next periodic request replaces it.

## 4.4 Error recovery

| Situation | Detected by | Action |
|---|---|---|
| INIT or INIT_ACK lost | Client timer (500 ms) | Client resends INIT with a fresh t1, up to 10 times. Server re-answers a known endpoint. |
| SYNC_REQ or SYNC_RESP lost | Nothing to do | The sample is skipped. The filter keeps working on the remaining samples. |
| DATA or DATA_ACK lost | Server RTO per client | Server resends DATA with attempt + 1 and doubles that client's RTO for the command. It stops after the ACK, after 5 attempts, or when the deadline has passed. |
| Duplicate DATA (sequence already pending or done) | Client | DATA_ACK status 1. The copy is otherwise ignored. |
| DATA arrives after its local deadline | Client | DATA_ACK status 2, deadline_miss is logged and the sequence is marked done. The command is never executed. |
| Deadline beyond the client's horizon | Client | The command is rejected and logged, as in Phase 1. |
| ACTION_CONFIRM lost | Server confirmation window | The client is listed as missing in the result. The run continues. |

## 4.5 Shutdown

The server exits after the result of the last command and a final summary record. A client exits when the configured number of sequences is done (executed or rejected), or when no DATA has arrived for 10 s, which covers the case where the server finished while the final packets were lost.

## 4.6 Sequence table

| Step | Coordinator | Client |
|---|---|---|
| 1 | Bind and wait for INIT. | Send INIT (t1). Retry every 500 ms until INIT_ACK. |
| 2 | Register the client and send INIT_ACK (t1, t2, t3). | Compute the first sample. Send 5 SYNC_REQ about 50 ms apart. |
| 3 | Answer every SYNC_REQ with SYNC_RESP during warm-up. | Update the filtered offset from each SYNC_RESP. |
| 4 | Send DATA (seq n, deadline, attempt 1) to all clients. | Stamp receipt, convert the deadline, send DATA_ACK. |
| 5 | Record the ACK, or resend DATA when the RTO expires. | Ignore duplicates (ACK 1). Drop late copies (ACK 2). |
| 6 | Keep answering SYNC_REQ. | Keep sending SYNC_REQ every 1000 ms. Execute the marker at the local deadline. |
| 7 | Collect ACTION_CONFIRM until target + 300 ms, then log the result. | Send ACTION_CONFIRM (marker time, local deadline, margin). |
| 8 | Wait about 200 ms and repeat from step 4, or log the summary and exit. | Wait for the next DATA, or exit when all commands are done or after 10 s without DATA. |

# 5. Reliability and Performance

## 5.1 Offset estimation and the min-RTT filter

Each exchange gives a sample (RTT, offset) using the formulas in section 2. The error of one sample is at most half the difference between the two one-way delays, so it grows with jitter. The client keeps the last 8 samples in a ring buffer. The filtered offset is the integer average of the offsets of the 4 samples with the lowest RTT:

```
best = the 4 samples with the lowest RTT among the last 8
filtered offset = floor(sum(offset of best) / 4)
```

A low RTT means both directions were fast, so the two one-way delays were close to each other and the offset is close to the truth. Averaging four of them reduces the remaining noise. Because the window only holds the last 8 samples (about 8 s at one sample per second), the estimate follows slow drift. The client logs every accepted sample with both the raw and the filtered offset, so the effect of the filter can be measured.

## 5.2 Retransmission timeout

The server keeps a smoothed RTT and an RTT variance per client, using the method of RFC 6298, from the time between sending DATA and receiving its DATA_ACK:

```
first sample:  SRTT = R;  RTTVAR = R / 2
later samples: RTTVAR = 0.75 * RTTVAR + 0.25 * |SRTT - R|
               SRTT   = 0.875 * SRTT + 0.125 * R
RTO = clamp(SRTT + 4 * RTTVAR, 20 ms, 200 ms)   (100 ms before any sample)
```

When the RTO expires without a DATA_ACK, DATA is resent with the attempt byte increased, and that client's RTO for the current command is doubled (exponential back-off). Only ACKs for first attempts update SRTT. An ACK that follows a resend could belong to either copy, so it would give a wrong sample (Karn's rule). The attempt byte also lets the client and the packet capture show which copy arrived.

## 5.3 Limits

Resending stops when the client acknowledges, after 5 attempts, or when the command's deadline has passed, because a copy that arrives after the deadline would only be dropped. The 200 ms upper clamp keeps several attempts possible within a 350 ms lead, and the 20 ms lower clamp avoids resending on loopback where the RTT is well below 1 ms.

## 5.4 Why commands are never executed late

The goal of the protocol is that all clients act at the same moment. A client that executes a command late increases the divergence for that sequence, and it does so silently. Dropping the command and reporting it (DATA_ACK status 2 and a deadline_miss log record) keeps the executed markers within the accuracy limit and makes the failure visible. Late copies are mainly produced by resends under bursty loss, which is why the loss scenario checks that every late copy was dropped.

## 5.5 Timing precision and cost

The client uses one select() loop with a timeout of at most 50 ms, so it can answer packets and sync timers while commands are pending. When a pending command is within 1.5 ms of its deadline the client busy-waits, which limits the scheduling error to the resolution of the monotonic clock plus Python overhead. Without loss, one command costs one DATA, one DATA_ACK and one ACTION_CONFIRM per client. Sync adds one SYNC_REQ and one SYNC_RESP per client per second, which is 32 + 18 bytes of UDP payload.

# 6. Experimental Evaluation Plan

## 6.1 Environment

All experiments run on Linux loopback (lo) with netem. The environment is recorded in the README and in `environment.json` for each scenario.

The runs were made on 19 December 2026 on Ubuntu 26.04.1 LTS under WSL2, kernel 6.18.58.1-microsoft-standard-WSL2, with Python 3.14.4, tc from iproute2-6.19.0 (libbpf 1.6.3) and tcpdump 4.99.6. This netem version accepts the `seed` option, and `seed 361` was used in every impaired scenario.

## 6.2 Scenarios

Each scenario is applied to lo before the runs and cleared afterwards by `netem/apply.sh` and `netem/clear.sh`. On lo, netem delays every packet once, so a delay of 50 ms applies to each direction and the RTT becomes about 100 ms.

| Scenario | netem command | Acceptance criterion |
|---|---|---|
| Baseline | none (`tc qdisc del dev lo root`) | All clients execute within 5 ms of each other. |
| Symmetric delay | `tc qdisc add dev lo root netem delay 50ms seed 361` | The RTT correctly offsets the delay. Divergence within 15 ms. |
| High jitter | `tc qdisc add dev lo root netem delay 40ms 20ms seed 361` | The rolling filtered offset is used. Divergence within 25 ms. |
| Bursty loss | `tc qdisc add dev lo root netem loss 5% 10% seed 361` | Late packets are identified and dropped. The run does not crash. |
| Stress (extra) | `tc qdisc add dev lo root netem delay 150ms 100ms loss 5% 10% seed 361`, 300 ms lead | Late packets are identified and dropped. The run does not crash. |

The project description writes the loss scenario as "loss 5% burst 10%", which is not valid tc syntax. `loss 5% 10%` means 5% loss with 10% correlation between successive losses, which produces bursts. 

The commands above are the ones recorded in each scenario's `netem.txt`. No deadline miss occurred in the bursty loss runs, so the stress variant was run as an extra scenario to exercise the late-drop path.

## 6.3 Simulated clock skew

All processes share one machine clock, so in Phase 1 the measured offset was always near zero and the offset maths was not really tested. In Phase 2, each client adds a fixed skew to its monotonic clock: +40, -25, +10 and -60 ms for clients 1 to 4. The correct offset is then about minus the skew. The skew is written to the client log for evaluation only and never goes on the wire. Because the real clock is shared, the true execution time on the server clock is `local_execution_us - skew_us`, and this value is used to compute divergence. This means offset errors show up in the divergence instead of being hidden.

## 6.4 Metrics

| Metric | Definition |
|---|---|
| execution_divergence_ms | For one sequence, the maximum minus the minimum true execution time on the server clock over the clients that executed it. |
| calculated_clock_offset | The filtered offset logged by each client. Its error is compared with the expected offset (minus the skew). |
| deadline_miss_count | The number of DATA copies that arrived after their local deadline and were dropped. |
| rtt_variance | The variance of the RTT of all sync samples in a run. |

Each run also records resends, duplicate DATA copies and missing confirmations. For every scenario the results report the minimum, median and maximum of each metric over the 5 runs.

## 6.5 Procedure

Each scenario has 5 runs of 50 commands with a 350 ms lead and 4 clients. Runs 1 and 2 of every scenario use the fixed port 39555 and are captured with `tcpdump -i lo udp port 39555`, giving 2 pcap files per scenario. The full set of runs is started with one command on Linux:

```
./run_experiments.sh
```

It applies each scenario, runs `experiment.py` 5 times, captures runs 1 and 2, and always clears netem at the end. The results are copied to `evidence/phase2/`. The table and plots in the report are produced with:

```
python3 analyze.py evidence/phase2
```

which writes `results_table.csv`, `results_table.md` and the plots in `evidence/phase2/plots/`.

# 7. Example Use Case Walkthrough

The trace follows sequence 10 in the high jitter scenario, run 1, for client 1 (skew +40 ms, so the expected offset is -40,000 us). The values come from `evidence/phase2/jitter/run-01/` (server.jsonl, client-1.jsonl, executions.csv) and the matching frames in `run-01.pcap`. Times are microseconds on the stated clock.

| Step | Packet or event | Clock | Time (us) | Notes |
|---|---|---|---|---|
| 1 | SYNC_REQ (t1) | client | 35,335,256,540 | Last sync before the command. |
| 2 | SYNC_RESP (t1, t2, t3) | server / client | t2 = 35,335,241,739, t3 = 35,335,241,907 | RTT 67,934 us, raw offset -48,768 us. Filtered offset after it: -35,870 us (8 samples). |
| 3 | DATA seq 10, attempt 1 | server | 35,336,075,087 | Deadline 35,336,424,800, set 350 ms after the command was scheduled. Frame 226. |
| 4 | DATA received | client | 35,336,159,176 | Local deadline = 35,336,424,800 - (-35,870) = 35,336,460,670. Arrival margin 301,494 us. |
| 5 | DATA_ACK status 0 | client | 35,336,159,207 | Frame 230. No resend was needed. |
| 6 | marker | client | 35,336,460,861 | 191 us after the local deadline. True server time = 35,336,460,861 - 40,000 = 35,336,420,861. |
| 7 | ACTION_CONFIRM | client to server | 35,336,460,861 | Local deadline 35,336,460,670, margin 301,494 us. Frame 241. Server estimate of execution: 35,336,424,991. |
| 8 | result | server | target 35,336,424,800 | Server-estimated divergence 248 us. True divergence 5,154 us (true errors -3.94, +0.97, -0.73 and -4.19 ms for clients 1 to 4). |

The filtered offset was -35.87 ms against the expected -40 ms, an error of 4.13 ms, while the raw sample of the last exchange was 8.77 ms off, so the filter halved the error. The client had 301.5 ms of the 350 ms lead left when DATA arrived and executed 0.19 ms after its local deadline, but because of the offset error the marker was 3.94 ms early on the true clock. The server's own estimate (248 us) cannot see offset errors, which is why the experiments compute divergence from the true execution times.
