"""ChronoTick/2 time authority and coordinator.

The server registers a fixed number of clients, answers clock sync requests at
any time, sends each deadline command, resends it to clients that have not
acknowledged it, and collects the execution confirmations.
"""

import argparse
from dataclasses import dataclass
import select
import socket
import sys

from protocol import (ACK_ACCEPTED, DEFAULT_PORT, Kind, MARKER, MAX_LEAD_US, MIN_LEAD_US,
                      emit, now_us, receive, send)


# Resend timer limits, in microseconds.
INITIAL_RTO_US = 100_000   # used before the first RTT sample
MIN_RTO_US = 20_000
MAX_RTO_US = 1_000_000     # resends still stop at the deadline
MAX_BACKOFF_US = 1_000_000 # upper limit after doubling
RTO_GRANULARITY_US = 10_000
LAST_CHANCE_GUARD_US = 20_000
REGISTER_POLL_US = 50_000
NEVER = float("inf")


@dataclass
class Client:
    """A registered client and its smoothed RTT (RFC 6298)."""
    client_id: int
    horizon_us: int
    srtt_us: float = None
    rttvar_us: float = None
    backoff_us: int = 0  # backed-off RTO kept until the next valid sample (Karn)

    def add_rtt_sample(self, rtt_us):
        self.backoff_us = 0
        if self.srtt_us is None:
            self.srtt_us = rtt_us
            self.rttvar_us = rtt_us / 2
        else:
            self.rttvar_us = 0.75 * self.rttvar_us + 0.25 * abs(self.srtt_us - rtt_us)
            self.srtt_us = 0.875 * self.srtt_us + 0.125 * rtt_us

    def rto_us(self):
        if self.srtt_us is None:
            rto = INITIAL_RTO_US
        else:
            rto = self.srtt_us + max(4 * self.rttvar_us, RTO_GRANULARITY_US)
            rto = int(min(max(rto, MIN_RTO_US), MAX_RTO_US))
        # After a resend, the next command starts with the backed-off value, so the
        # first copy can be acknowledged and give an RTT sample (Karn's algorithm).
        return max(rto, self.backoff_us)

    def last_chance_us(self, target_us):
        """Latest send time that should still reach the client before the deadline."""
        if self.srtt_us is None:
            return NEVER
        return target_us - int(self.srtt_us / 2) - LAST_CHANCE_GUARD_US


@dataclass
class Delivery:
    """Progress of one command towards one client."""
    rto_us: int
    last_chance_us: int
    attempts: int = 0
    first_send_us: int = 0
    last_send_us: int = 0
    acked: bool = False
    error_us: int = None

    def rto_expiry_us(self):
        return self.last_send_us + self.rto_us

    def resend_at_us(self):
        if self.last_send_us < self.last_chance_us:
            return min(self.rto_expiry_us(), self.last_chance_us)
        return self.rto_expiry_us()


@dataclass
class Command:
    seq: int
    target_us: int
    deliveries: dict
    resends: int = 0


class Coordinator:
    def __init__(self, sock, expected_clients, lead_us, max_attempts, last_chance=True):
        self.sock = sock
        self.expected_clients = expected_clients
        self.lead_us = lead_us
        self.max_attempts = max_attempts
        self.last_chance = last_chance
        self.clients = {}          # peer -> Client
        self.command = None        # the one outstanding Command, if any
        self.total_resends = 0
        self.sync_replies = 0
        self.handlers = {
            Kind.INIT: self.on_init,
            Kind.SYNC_REQ: self.on_sync_req,
            Kind.DATA_ACK: self.on_data_ack,
            Kind.ACTION_CONFIRM: self.on_confirm,
        }

    # ----- event loop -------------------------------------------------------

    def poll(self, stop_us):
        """Handle incoming packets and resend timers until stop_us."""
        while (current_us := now_us()) < stop_us:
            wake_us = min(stop_us, self.next_resend_us())
            timeout_s = max(0, wake_us - current_us) / 1e6  # a resend may already be overdue
            readable, _, _ = select.select([self.sock], [], [], timeout_s)
            if readable:
                packet, peer, received_us = receive(self.sock)
                handler = packet and self.handlers.get(packet.kind)
                if handler:
                    handler(packet, peer, received_us)
            self.resend_due()

    # ----- message handlers ------------------------------------------------

    def on_init(self, packet, peer, received_us):
        if packet.seq != 0:
            return
        client_id, horizon_us = packet.body
        known = self.clients.get(peer)
        if known:
            # Our INIT_ACK was probably lost. Answer again for the same peer and ID.
            if known.client_id == client_id:
                self.reply_clock(Kind.INIT_ACK, 0, packet, peer, received_us)
                emit("init_repeat", client_id=client_id)
            return
        if not self.can_register(client_id, horizon_us):
            emit("registration_rejected", client_id=client_id, peer=list(peer))
            return
        self.clients[peer] = Client(client_id, horizon_us)
        self.reply_clock(Kind.INIT_ACK, 0, packet, peer, received_us)
        emit("registered", client_id=client_id, horizon_us=horizon_us)

    def on_sync_req(self, packet, peer, received_us):
        if peer not in self.clients:
            emit("sync_rejected", peer=list(peer), reason="unregistered")
            return
        self.reply_clock(Kind.SYNC_RESP, packet.seq, packet, peer, received_us)
        self.sync_replies += 1

    def on_data_ack(self, packet, peer, received_us):
        delivery = self.delivery_for(packet, peer)
        if delivery is None:
            return
        _, status = packet.body
        client = self.clients[peer]
        emit("data_acked", seq=packet.seq, client_id=client.client_id,
             attempt=delivery.attempts, status=status)
        if delivery.acked:
            return
        delivery.acked = True
        # Karn's rule: after a resend we cannot tell which copy was acknowledged.
        if delivery.attempts == 1 and status == ACK_ACCEPTED:
            client.add_rtt_sample(received_us - delivery.first_send_us)

    def on_confirm(self, packet, peer, _received_us):
        delivery = self.delivery_for(packet, peer)
        if delivery is None or delivery.error_us is not None:
            return
        local_due_us, margin_us = packet.body
        client = self.clients[peer]
        if not 0 < margin_us <= client.horizon_us or packet.timestamp_us < local_due_us:
            emit("confirmation_rejected", client_id=client.client_id, seq=packet.seq)
            return
        delivery.error_us = packet.timestamp_us - local_due_us
        delivery.acked = True  # a confirmation also proves DATA arrived
        target_us = self.command.target_us
        emit("confirmation", seq=packet.seq, client_id=client.client_id, target_us=target_us,
             execution_server_us=target_us + delivery.error_us, error_us=delivery.error_us,
             local_execution_us=packet.timestamp_us, lead_at_receive_us=margin_us)

    # ----- helpers ----------------------------------------------------------

    def reply_clock(self, kind, seq, packet, peer, received_us):
        """Send INIT_ACK or SYNC_RESP: body (t1, t2), header timestamp t3."""
        send(self.sock, peer, kind, seq, now_us(), packet.timestamp_us, received_us)

    def can_register(self, client_id, horizon_us):
        used_ids = {client.client_id for client in self.clients.values()}
        return (len(self.clients) < self.expected_clients and client_id != 0
                and client_id not in used_ids and self.lead_us <= horizon_us <= MAX_LEAD_US)

    def delivery_for(self, packet, peer):
        """The delivery this packet refers to, or None if it is stale or unknown."""
        if self.command is None or packet.seq != self.command.seq:
            return None
        return self.command.deliveries.get(peer)

    # ----- sending and resending -------------------------------------------

    def send_data(self, peer, delivery):
        delivery.attempts += 1
        delivery.last_send_us = now_us()
        if delivery.attempts == 1:
            delivery.first_send_us = delivery.last_send_us
        send(self.sock, peer, Kind.DATA, self.command.seq, delivery.last_send_us,
             MARKER, self.command.target_us, delivery.attempts)

    def needs_resend(self, delivery):
        return not delivery.acked and 0 < delivery.attempts < self.max_attempts

    def next_resend_us(self):
        if self.command is None:
            return NEVER
        due_us = min((d.resend_at_us() for d in self.command.deliveries.values()
                      if self.needs_resend(d)), default=NEVER)
        # No resends after the deadline, so do not wake up for them.
        return due_us if due_us < self.command.target_us else NEVER

    def resend_due(self):
        command = self.command
        current_us = now_us()
        if command is None or current_us >= command.target_us:
            return  # a copy sent after the deadline would only be dropped
        for peer, delivery in command.deliveries.items():
            if not self.needs_resend(delivery) or current_us < delivery.resend_at_us():
                continue
            used_rto_us = delivery.rto_us
            client = self.clients[peer]
            last_chance = current_us < delivery.rto_expiry_us()
            if not last_chance:
                delivery.rto_us = min(delivery.rto_us * 2, MAX_BACKOFF_US)
                client.backoff_us = max(client.backoff_us, delivery.rto_us)
            self.send_data(peer, delivery)
            command.resends += 1
            self.total_resends += 1
            emit("data_resend", seq=command.seq, client_id=self.clients[peer].client_id,
                 attempt=delivery.attempts, rto_us=used_rto_us, last_chance=last_chance)

    # ----- run phases -------------------------------------------------------

    def register(self, timeout_s):
        stop_us = now_us() + round(timeout_s * 1_000_000)
        while len(self.clients) < self.expected_clients:
            if now_us() >= stop_us:
                raise TimeoutError("timed out waiting for INIT")
            self.poll(min(stop_us, now_us() + REGISTER_POLL_US))

    def coordinate(self, seq, confirm_wait_us):
        """Run one command. Returns True if any confirmation is missing."""
        target_us = now_us() + self.lead_us
        deliveries = {}
        for peer, client in self.clients.items():
            last_chance_us = client.last_chance_us(target_us) if self.last_chance else NEVER
            deliveries[peer] = Delivery(client.rto_us(), last_chance_us)
        self.command = Command(seq, target_us, deliveries)
        for peer, delivery in deliveries.items():
            self.send_data(peer, delivery)
        self.poll(self.command.target_us + confirm_wait_us)
        missing = self.report(self.command)
        self.command = None
        return bool(missing)

    def report(self, command):
        errors = [d.error_us for d in command.deliveries.values() if d.error_us is not None]
        missing = sorted(self.clients[peer].client_id
                         for peer, d in command.deliveries.items() if d.error_us is None)
        if missing:
            emit("missing_confirmations", seq=command.seq, client_ids=missing)
        emit("result", seq=command.seq, target_us=command.target_us, clients=len(errors),
             divergence_us=max(errors) - min(errors) if errors else None,
             max_abs_error_us=max(map(abs, errors)) if errors else None,
             missing=missing, resends=command.resends)
        return missing


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--clients", type=int, default=4)
    parser.add_argument("--commands", type=int, default=1)
    parser.add_argument("--lead-ms", type=int, default=350)
    parser.add_argument("--startup-timeout", type=float, default=30)
    parser.add_argument("--warmup-ms", type=int, default=1500,
                        help="time to answer sync requests before the first command")
    parser.add_argument("--confirm-wait-ms", type=int, default=300,
                        help="how long after the deadline to wait for confirmations")
    parser.add_argument("--gap-ms", type=int, default=200,
                        help="pause between commands; sync requests are still answered")
    parser.add_argument("--max-attempts", type=int, default=5)
    parser.add_argument("--no-last-chance", action="store_true",
                        help="only resend after a timeout (for comparison)")
    parser.add_argument("--linger-ms", type=int, default=1000,
                        help="keep answering late packets before exiting")
    args = parser.parse_args()
    valid = (0 <= args.port <= 65535 and 1 <= args.clients <= 65535
             and 1 <= args.commands <= 0xFFFFFFFF and args.startup_timeout > 0
             and MIN_LEAD_US <= args.lead_ms * 1000 <= MAX_LEAD_US
             and 1 <= args.max_attempts <= 255
             and min(args.warmup_ms, args.confirm_wait_ms, args.gap_ms, args.linger_ms) >= 0)
    if not valid:
        parser.error("check port, counts, timeouts, attempts and 300-1000 ms lead")
    return args


def run(sock, args):
    server = Coordinator(sock, args.clients, args.lead_ms * 1000, args.max_attempts,
                         not args.no_last_chance)
    server.register(args.startup_timeout)
    server.poll(now_us() + args.warmup_ms * 1000)
    incomplete = 0
    for seq in range(1, args.commands + 1):
        incomplete += server.coordinate(seq, args.confirm_wait_ms * 1000)
        server.poll(now_us() + args.gap_ms * 1000)
    server.poll(now_us() + args.linger_ms * 1000)
    emit("summary", commands=args.commands, clients=len(server.clients),
         incomplete_commands=incomplete, total_resends=server.total_resends,
         sync_replies=server.sync_replies)


def main():
    args = parse_args()
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.bind((args.bind, args.port))
            emit("listening", host=sock.getsockname()[0], port=sock.getsockname()[1])
            run(sock, args)
    except OSError as exc:  # TimeoutError is a subclass of OSError
        emit("error", message=str(exc))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
