"""ChronoTick/2 client: clock synchronization, reliable command receipt and execution."""

import argparse
import collections
import select
import socket
import sys
import time

from protocol import (
    ACK_ACCEPTED, ACK_DUPLICATE, ACK_LATE, DEFAULT_HORIZON_US, DEFAULT_PORT,
    Kind, MARKER, MAX_LEAD_US, MIN_LEAD_US, emit, now_us, receive, send,
)


SKEW_US = 0
DRIFT_PPM = 0
START_US = now_us()
SPIN_US = 20_000 if sys.platform == "win32" else 1_500


def local_now():
    """Return this client's simulated monotonic clock."""
    now = now_us()
    return now + SKEW_US + (now - START_US) * DRIFT_PPM // 1_000_000


def expected_offset():
    """True server minus client offset, logged for the evaluation only."""
    return now_us() - local_now()


def calculate_rtt_offset(t1, t2, t3, t4):
    rtt_us = (t4 - t1) - (t3 - t2)
    offset_us = ((t2 - t1) + (t3 - t4)) // 2
    return rtt_us, offset_us


def filtered_offset(samples):
    """Average offsets from the four samples with the lowest RTT."""
    best = sorted(samples, key=lambda sample: sample[0])[:4]
    return sum(offset for _, offset in best) // len(best)


def sync(sock, server, client_id, horizon_us):
    """Register with the server, retrying INIT up to ten times."""
    for attempt in range(1, 11):
        t1 = local_now()
        send(sock, server, Kind.INIT, 0, t1, client_id, horizon_us)
        stop = time.monotonic() + 0.5
        while time.monotonic() < stop:
            sock.settimeout(max(0.001, stop - time.monotonic()))
            try:
                packet, peer, _received_us = receive(sock)
                t4 = local_now()
            except socket.timeout:
                break
            if packet is None or peer != server or packet.kind != Kind.INIT_ACK or packet.seq != 0:
                continue
            echoed_t1, t2 = packet.body
            t3 = packet.timestamp_us
            rtt_us, offset_us = calculate_rtt_offset(t1, t2, t3, t4)
            if echoed_t1 != t1 or t3 < t2 or rtt_us < 0:
                continue
            sock.settimeout(None)
            samples = collections.deque([(rtt_us, offset_us)], maxlen=8)
            emit("sync", client_id=client_id, rtt_us=rtt_us,
                 raw_offset_us=offset_us, offset_us=offset_us, samples=len(samples),
                 expected_offset_us=expected_offset())
            return samples
    sock.settimeout(None)
    raise TimeoutError("INIT failed after 10 attempts")


def request_sync(sock, server, client_id, outstanding):
    t1 = local_now()
    outstanding[t1] = time.monotonic() + 2.0
    send(sock, server, Kind.SYNC_REQ, 0, t1, client_id)


def accept_sync_response(packet, received_us, outstanding, samples, client_id):
    echoed_t1, t2 = packet.body
    t3 = packet.timestamp_us
    t1 = echoed_t1
    if t1 not in outstanding or t3 < t2:
        return
    del outstanding[t1]
    rtt_us, raw_offset = calculate_rtt_offset(t1, t2, t3, received_us)
    if rtt_us < 0:
        return
    samples.append((rtt_us, raw_offset))
    offset = filtered_offset(samples)
    emit("sync", client_id=client_id, rtt_us=rtt_us,
         raw_offset_us=raw_offset, offset_us=offset, samples=len(samples),
         expected_offset_us=expected_offset())


def initial_sync_burst(sock, server, client_id, samples):
    """Collect a five-request warm-up burst, approximately 50 ms apart."""
    outstanding = {}
    for _ in range(5):
        request_sync(sock, server, client_id, outstanding)
        end = time.monotonic() + 0.05
        while time.monotonic() < end:
            readable, _, _ = select.select([sock], [], [], max(0, end - time.monotonic()))
            if not readable:
                break
            packet, peer, _received_us = receive(sock)
            received_us = local_now()
            if packet and peer == server and packet.kind == Kind.SYNC_RESP:
                accept_sync_response(packet, received_us, outstanding, samples, client_id)
    # Give the final response a short opportunity to arrive.
    end = time.monotonic() + 0.1
    while outstanding and time.monotonic() < end:
        readable, _, _ = select.select([sock], [], [], end - time.monotonic())
        if not readable:
            break
        packet, peer, _received_us = receive(sock)
        received_us = local_now()
        if packet and peer == server and packet.kind == Kind.SYNC_RESP:
            accept_sync_response(packet, received_us, outstanding, samples, client_id)


def execute(sock, server, client_id, horizon_us, samples, count):
    pending = {}  # sequence -> (local due time, arrival margin)
    done = set()
    outstanding_sync = {}
    next_sync = time.monotonic() + 1.0
    last_data_at = time.monotonic()

    while len(done) < count:
        now_clock = local_now()
        now_mono = time.monotonic()
        next_due = min((item[0] for item in pending.values()), default=None)
        timeout = max(0.0, next_sync - now_mono)
        if next_due is not None:
            timeout = min(timeout, max(0.0, (next_due - SPIN_US - now_clock) / 1_000_000))
        timeout = min(timeout, 0.05)

        readable, _, _ = select.select([sock], [], [], timeout)
        if readable:
            packet, peer, _received_us = receive(sock)
            received_us = local_now()
            if packet is not None and peer == server:
                if packet.kind == Kind.SYNC_RESP:
                    accept_sync_response(packet, received_us, outstanding_sync,
                                         samples, client_id)
                elif packet.kind == Kind.DATA:
                    last_data_at = time.monotonic()
                    action, deadline_us, attempt = packet.body
                    seq = packet.seq
                    if seq in pending or seq in done:
                        send(sock, server, Kind.DATA_ACK, seq, local_now(),
                             local_now(), ACK_DUPLICATE)
                        emit("duplicate_data", seq=seq, client_id=client_id, attempt=attempt)
                    else:
                        offset = filtered_offset(samples)
                        local_due = deadline_us - offset
                        margin = local_due - received_us
                        if margin <= 0:
                            send(sock, server, Kind.DATA_ACK, seq, local_now(),
                                 local_now(), ACK_LATE)
                            emit("deadline_miss", seq=seq, client_id=client_id,
                                 attempt=attempt, lead_at_receive_us=margin)
                            done.add(seq)
                        elif margin > horizon_us:
                            # Reject outside the agreed horizon as a late/unacceptable command.
                            send(sock, server, Kind.DATA_ACK, seq, local_now(),
                                 local_now(), ACK_LATE)
                            emit("deadline_miss", seq=seq, client_id=client_id,
                                 attempt=attempt, lead_at_receive_us=-margin)
                            done.add(seq)
                        elif action != MARKER:
                            emit("unsupported_action", seq=seq, action=action)
                            done.add(seq)
                        else:
                            pending[seq] = (local_due, margin)
                            send(sock, server, Kind.DATA_ACK, seq, local_now(),
                                 local_now(), ACK_ACCEPTED)

        # Execute commands once they are within SPIN_US of their local due time.
        for seq, (local_due, margin) in list(pending.items()):
            remaining = local_due - local_now()
            if remaining <= SPIN_US:
                while local_now() < local_due:
                    pass
                actual_us = local_now()
                emit("marker", actual_us, seq=seq, client_id=client_id,
                     local_due_us=local_due, lead_at_receive_us=margin,
                     offset_used_us=filtered_offset(samples), skew_us=SKEW_US,
                     true_us=actual_us + expected_offset())
                send(sock, server, Kind.ACTION_CONFIRM, seq, actual_us,
                     local_due, margin)
                del pending[seq]
                done.add(seq)

        now_mono = time.monotonic()
        if now_mono >= next_sync:
            request_sync(sock, server, client_id, outstanding_sync)
            next_sync = now_mono + 1.0
        # Expire unanswered sync requests so the table cannot grow indefinitely.
        for t1, expiry in list(outstanding_sync.items()):
            if time.monotonic() > expiry:
                del outstanding_sync[t1]
        if time.monotonic() - last_data_at >= 10.0:
            emit("client_idle_timeout", client_id=client_id, completed=len(done), expected=count)
            break


def main():
    global SKEW_US, DRIFT_PPM
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--id", type=int, required=True)
    parser.add_argument("--commands", type=int, default=1)
    parser.add_argument("--horizon-ms", type=int, default=DEFAULT_HORIZON_US // 1000)
    parser.add_argument("--skew-ms", type=int, default=0)
    parser.add_argument("--drift-ppm", type=int, default=0)
    args = parser.parse_args()
    horizon_us = args.horizon_ms * 1000
    SKEW_US = args.skew_ms * 1000
    DRIFT_PPM = args.drift_ppm
    if not (1 <= args.port <= 65535 and 1 <= args.id <= 65535
            and 1 <= args.commands <= 0xFFFFFFFF
            and MIN_LEAD_US <= horizon_us <= MAX_LEAD_US):
        parser.error("check port, client ID, command count and 300-1000 ms horizon")
    try:
        server = (socket.gethostbyname(args.host), args.port)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            samples = sync(sock, server, args.id, horizon_us)
            initial_sync_burst(sock, server, args.id, samples)
            execute(sock, server, args.id, horizon_us, samples, args.commands)
    except (OSError, TimeoutError) as exc:
        emit("error", message=str(exc))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
