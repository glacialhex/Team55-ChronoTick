"""Wire format and packet logging for ChronoTick/2."""

from dataclasses import dataclass
from enum import IntEnum
import json
import struct
import time


MAGIC = b"CT"
VERSION = 2
MAX_PACKET = 256
DEFAULT_PORT = 39555
MIN_LEAD_US = 300_000
MAX_LEAD_US = 1_000_000
DEFAULT_HORIZON_US = 1_000_000
MARKER = 1

HEADER = struct.Struct("!2sBBIQ")
INIT_BODY = struct.Struct("!HI")
INIT_ACK_BODY = struct.Struct("!QQ")
DATA_BODY = struct.Struct("!BQB")
CONFIRM_BODY = struct.Struct("!QI")
SYNC_REQ_BODY = struct.Struct("!H")
SYNC_RESP_BODY = INIT_ACK_BODY
DATA_ACK_BODY = struct.Struct("!QB")

ACK_ACCEPTED, ACK_DUPLICATE, ACK_LATE = 0, 1, 2


class Kind(IntEnum):
    INIT = 1
    INIT_ACK = 2
    DATA = 3
    ACTION_CONFIRM = 4
    SYNC_REQ = 5
    SYNC_RESP = 6
    DATA_ACK = 7


BODY_FORMAT = {
    Kind.INIT: INIT_BODY,
    Kind.INIT_ACK: INIT_ACK_BODY,
    Kind.DATA: DATA_BODY,
    Kind.ACTION_CONFIRM: CONFIRM_BODY,
    Kind.SYNC_REQ: SYNC_REQ_BODY,
    Kind.SYNC_RESP: SYNC_RESP_BODY,
    Kind.DATA_ACK: DATA_ACK_BODY,
}


def now_us():
    return time.perf_counter_ns() // 1000


@dataclass(frozen=True)
class Packet:
    kind: Kind
    seq: int
    timestamp_us: int
    body: tuple


def encode(kind, seq, timestamp_us, *body):
    return HEADER.pack(MAGIC, VERSION, kind, seq, timestamp_us) + BODY_FORMAT[kind].pack(*body)


def decode(raw):
    if not HEADER.size <= len(raw) <= MAX_PACKET:
        raise ValueError("invalid datagram size")
    magic, version, kind_value, seq, timestamp_us = HEADER.unpack_from(raw)
    if magic != MAGIC or version != VERSION:
        raise ValueError("unknown protocol or version")
    kind = Kind(kind_value)
    body_format = BODY_FORMAT[kind]
    if len(raw) != HEADER.size + body_format.size:
        raise ValueError("wrong body length")
    return Packet(kind, seq, timestamp_us, body_format.unpack_from(raw, HEADER.size))


def emit(event, at_us=None, **fields):
    if at_us is None:
        at_us = now_us()
    print(json.dumps({"event": event, "at_us": at_us, **fields}, separators=(",", ":")), flush=True)


def send(sock, peer, kind, seq, timestamp_us, *body):
    raw = encode(kind, seq, timestamp_us, *body)
    sock.sendto(raw, peer)
    emit("send", kind=kind.name, seq=seq, peer=list(peer), bytes=len(raw),
         header_us=timestamp_us, body=body)


def receive(sock):
    try:
        raw, peer = sock.recvfrom(65535)
    except ConnectionResetError:
        emit("recv_reset")
        return None, None, now_us()
    received_us = now_us()
    try:
        packet = decode(raw)
    except ValueError as exc:
        emit("recv_invalid", received_us, peer=list(peer), bytes=len(raw), reason=str(exc))
        return None, peer, received_us
    emit("recv", received_us, kind=packet.kind.name, seq=packet.seq, peer=list(peer),
         bytes=len(raw), header_us=packet.timestamp_us, body=packet.body)
    return packet, peer, received_us


def _self_test():
    """Check that every packet type can be encoded and decoded unchanged."""
    examples = {
        Kind.INIT: (1, 1_000_000),
        Kind.INIT_ACK: (100, 200),
        Kind.DATA: (MARKER, 500_000, 1),
        Kind.ACTION_CONFIRM: (500_000, 10_000),
        Kind.SYNC_REQ: (1,),
        Kind.SYNC_RESP: (100, 200),
        Kind.DATA_ACK: (300_000, ACK_ACCEPTED),
    }
    for kind, body in examples.items():
        raw = encode(kind, 7, 123_456, *body)
        decoded = decode(raw)
        expected = Packet(kind, 7, 123_456, body)
        assert decoded == expected, (kind, decoded, expected)
    print("protocol.py self-test passed: all 7 packet types")


if __name__ == "__main__":
    _self_test()
