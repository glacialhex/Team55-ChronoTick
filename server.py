"""ChronoTick time authority and coordinator for the Phase 1 local baseline."""

import argparse
import socket
import sys

from protocol import (DEFAULT_PORT, Kind, MARKER, MAX_LEAD_US, MIN_LEAD_US,
                      emit, now_us, receive, send)


def register_clients(sock, count, lead_us, timeout):
    clients = {}
    used_ids = set()
    stop_us = now_us() + round(timeout * 1_000_000)
    while len(clients) < count:
        remaining_us = stop_us - now_us()
        if remaining_us <= 0:
            raise TimeoutError("timed out waiting for INIT")
        sock.settimeout(remaining_us / 1_000_000)
        packet, peer, received_us = receive(sock)
        if packet is None or packet.kind != Kind.INIT or packet.seq != 0:
            continue
        client_id, horizon_us = packet.body
        if (client_id == 0 or client_id in used_ids or peer in clients
                or not lead_us <= horizon_us <= MAX_LEAD_US):
            emit("registration_rejected", client_id=client_id, peer=list(peer))
            continue
        clients[peer] = (client_id, horizon_us)
        used_ids.add(client_id)
        send(sock, peer, Kind.INIT_ACK, 0, now_us(), packet.timestamp_us, received_us)
        emit("registered", client_id=client_id, horizon_us=horizon_us)
    return clients


def coordinate(sock, clients, seq, lead_us):
    sent_us = now_us()
    target_us = sent_us + lead_us
    for peer in clients:
        send(sock, peer, Kind.DATA, seq, sent_us, MARKER, target_us)

    confirmations = {}
    stop_us = target_us + 1_000_000
    while len(confirmations) < len(clients):
        remaining_us = stop_us - now_us()
        if remaining_us <= 0:
            break
        sock.settimeout(remaining_us / 1_000_000)
        try:
            packet, peer, _ = receive(sock)
        except TimeoutError:
            break
        if (packet is None or packet.kind != Kind.ACTION_CONFIRM or packet.seq != seq
                or peer not in clients or peer in confirmations):
            continue
        local_due_us, margin_us = packet.body
        client_id, horizon_us = clients[peer]
        if not 0 < margin_us <= horizon_us or packet.timestamp_us < local_due_us:
            emit("confirmation_rejected", client_id=client_id, seq=seq)
            continue
        error_us = packet.timestamp_us - local_due_us
        confirmations[peer] = error_us
        emit("confirmation", seq=seq, client_id=client_id, target_us=target_us,
             execution_server_us=target_us + error_us, error_us=error_us,
             local_execution_us=packet.timestamp_us, lead_at_receive_us=margin_us)
    if len(confirmations) != len(clients):
        missing = sorted(client_id for peer, (client_id, _) in clients.items()
                         if peer not in confirmations)
        emit("missing_confirmations", seq=seq, client_ids=missing)
        raise TimeoutError(f"missing confirmations for command {seq}: {missing}")
    errors = list(confirmations.values())
    emit("result", seq=seq, target_us=target_us, clients=len(errors),
         divergence_us=max(errors) - min(errors), max_abs_error_us=max(map(abs, errors)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--clients", type=int, default=4)
    parser.add_argument("--commands", type=int, default=1)
    parser.add_argument("--lead-ms", type=int, default=350)
    parser.add_argument("--startup-timeout", type=float, default=30)
    args = parser.parse_args()
    lead_us = args.lead_ms * 1000
    if not (0 <= args.port <= 65535 and 1 <= args.clients <= 65535
            and 1 <= args.commands <= 0xFFFFFFFF and args.startup_timeout > 0
            and MIN_LEAD_US <= lead_us <= MAX_LEAD_US):
        parser.error("check port, client and command counts, timeout and 300-1000 ms lead")
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.bind((args.bind, args.port))
            emit("listening", host=sock.getsockname()[0], port=sock.getsockname()[1])
            clients = register_clients(sock, args.clients, lead_us, args.startup_timeout)
            for seq in range(1, args.commands + 1):
                coordinate(sock, clients, seq, lead_us)
    except OSError as exc:
        emit("error", message=str(exc))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
