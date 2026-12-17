"""ChronoTick executor. The only action records an in-process marker."""

import argparse
import select
import socket
import sys
import time

from protocol import (DEFAULT_HORIZON_US, DEFAULT_PORT, Kind, MARKER, MAX_LEAD_US,
                      MIN_LEAD_US, emit, now_us, receive, send)


def sync(sock, server, client_id, horizon_us):
    t1 = now_us()
    send(sock, server, Kind.INIT, 0, t1, client_id, horizon_us)
    stop_us = t1 + 5_000_000
    while True:
        remaining_us = stop_us - now_us()
        if remaining_us <= 0:
            raise TimeoutError("timed out waiting for INIT_ACK")
        sock.settimeout(remaining_us / 1_000_000)
        packet, peer, t4 = receive(sock)
        if packet is None or peer != server or packet.kind != Kind.INIT_ACK or packet.seq != 0:
            continue
        echoed_t1, t2 = packet.body
        t3 = packet.timestamp_us
        rtt_us = (t4 - t1) - (t3 - t2)
        if echoed_t1 != t1 or t3 < t2 or rtt_us < 0:
            continue
        offset_us = ((t2 - t1) + (t3 - t4)) // 2
        emit("sync", client_id=client_id, rtt_us=rtt_us, offset_us=offset_us)
        sock.settimeout(None)
        return offset_us


def wait_until(local_due_us):
    while True:
        remaining_us = local_due_us - now_us()
        if remaining_us <= 0:
            return
        # Sleep most of the interval and check the clock during the final millisecond.
        if remaining_us > 1000:
            time.sleep((remaining_us - 1000) / 1_000_000)


def execute(sock, server, client_id, horizon_us, offset_us, count):
    last_seq = 0
    markers = []
    while len(markers) < count:
        readable, _, _ = select.select([sock], [], [], 35)
        if not readable:
            raise TimeoutError("timed out waiting for DATA")
        packet, peer, received_us = receive(sock)
        if packet is None or peer != server or packet.kind != Kind.DATA or packet.seq <= last_seq:
            continue
        action, target_us = packet.body
        if action != MARKER:
            emit("unsupported_action", seq=packet.seq, action=action)
            continue
        local_due_us = target_us - offset_us
        margin_us = local_due_us - received_us
        if margin_us <= 0:
            emit("deadline_miss", seq=packet.seq, client_id=client_id, lead_at_receive_us=margin_us)
            continue
        if margin_us > horizon_us:
            emit("beyond_horizon", seq=packet.seq, client_id=client_id, lead_at_receive_us=margin_us)
            continue
        last_seq = packet.seq
        wait_until(local_due_us)
        actual_us = now_us()
        markers.append((packet.seq, actual_us))
        send(sock, server, Kind.ACTION_CONFIRM, packet.seq, actual_us, local_due_us, margin_us)
        emit("marker", actual_us, seq=packet.seq, client_id=client_id,
             local_due_us=local_due_us, lead_at_receive_us=margin_us)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--id", type=int, required=True)
    parser.add_argument("--commands", type=int, default=1)
    parser.add_argument("--horizon-ms", type=int, default=DEFAULT_HORIZON_US // 1000)
    args = parser.parse_args()
    horizon_us = args.horizon_ms * 1000
    if not (1 <= args.port <= 65535 and 1 <= args.id <= 65535
            and 1 <= args.commands <= 0xFFFFFFFF and MIN_LEAD_US <= horizon_us <= MAX_LEAD_US):
        parser.error("check port, client ID, command count and 300-1000 ms horizon")
    try:
        server = (socket.gethostbyname(args.host), args.port)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            offset_us = sync(sock, server, args.id, horizon_us)
            execute(sock, server, args.id, horizon_us, offset_us, args.commands)
    except OSError as exc:
        emit("error", message=str(exc))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
