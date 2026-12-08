"""Two-channel hardware test for the LIN bridge.

Runs the real ``Bridge`` class against the USBCANFD-200U with LIN0 and LIN1
physically wired together, so everything below the COM port is exercised:
record parsing, publish/header sequencing, the one-shot publish release,
slave-response table, checksum pass-through.

Phases
  1. LIN0 master -> LIN1 slave : data integrity
  2. LIN1 master -> LIN0 slave : data integrity
  3. slave response (从写): LIN0 calls, LIN1 answers
  4. realistic two-way: LIN0 sends 0x24 and calls 0x1A, LIN1 answers 0x1A
  5. informational: both channels as master (invalid LIN topology - collisions)

Run:  python tools/two_channel_test.py
"""

from __future__ import annotations

import collections
import sys
import threading
import time
from pathlib import Path

BRIDGE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BRIDGE_DIR))

from zlg_lin_bridge import protocol                      # noqa: E402
from zlg_lin_bridge.bridge import Bridge, BridgeConfig    # noqa: E402

SDK = str(BRIDGE_DIR.parent / "docs" / "python")
WARMUP = 5          # LIN slaves need a few frames for baud synchronisation


class LoopTransport:
    """Fake app-side serial port: the test feeds records, collects replies."""

    def __init__(self) -> None:
        self.is_open = False
        self._in = bytearray()
        self._out = bytearray()
        self._lock = threading.Lock()
        self.parser = protocol.StreamParser()
        self.app_frames: list[protocol.Frame] = []

    def open(self) -> None:
        self.is_open = True

    def close(self) -> None:
        self.is_open = False

    def read(self, size: int = 256) -> bytes:
        with self._lock:
            if self._in:
                chunk = bytes(self._in[:size])
                del self._in[:size]
                return chunk
        time.sleep(0.004)
        return b""

    def write(self, data: bytes) -> int:
        with self._lock:
            self._out.extend(data)
        for frame in self.parser.feed(bytes(data)):
            self.app_frames.append(frame)
        return len(data)

    def feed(self, data: bytes) -> None:
        with self._lock:
            self._in.extend(data)

    def take(self) -> list[protocol.Frame]:
        with self._lock:
            frames, self.app_frames = self.app_frames, []
        return frames


def make_bridge(channel: int, master: bool) -> tuple[Bridge, LoopTransport]:
    cfg = BridgeConfig(
        sdk_dir=SDK, serial_port=f"FAKE{channel}", zlg_channel=channel,
        lin_baud=19200, master=master, checksum=protocol.STATUS_ENHANCED,
        trace_path="", echo_tx_frames=False,
    )
    transport = LoopTransport()
    return Bridge(cfg, serial_port=transport, log=lambda l, t: None), transport


def data_record(frame_id: int, payload: bytes) -> bytes:
    return protocol.pack_lin_data(frame_id, payload, None, 0x02)


def header_request(frame_id: int) -> bytes:
    return protocol.pack_lin_data(frame_id, b"", 0, 0x02)


def count(frames, frame_id, payload=None):
    ok = empty = other = 0
    for f in frames:
        if f.kind is not protocol.Kind.LIN_DATA:
            continue
        if f.id == frame_id and f.data and (payload is None or f.data == payload):
            ok += 1
        elif f.id == frame_id and not f.data:
            empty += 1
        else:
            other += 1
    return ok, empty, other


class Report:
    def __init__(self) -> None:
        self.problems: list[str] = []
        self.info: list[str] = []

    def expect(self, label: str, got: int, want: int, extra: str = "") -> None:
        mark = "ok " if got >= want else "FAIL"
        print(f"    {mark} {label}: {got}/{want} {extra}", flush=True)
        if got < want:
            self.problems.append(f"{label}: {got}/{want} {extra}")


def phase_send(rep, tx_master, rx_master, frame_id, payload, n=50, period=0.02):
    tx, txp = make_bridge(0, tx_master)
    rx, rxp = make_bridge(1, rx_master)
    tx.start(); rx.start(); time.sleep(0.3)
    try:
        rxp.take(); txp.take()
        for _ in range(n):
            txp.feed(data_record(frame_id, payload))
            time.sleep(period)
        time.sleep(0.35)
        ok, empty, other = count(rxp.take(), frame_id, payload)
        rep.expect(f"0x{frame_id:02X} delivered", ok, int(n * 0.98),
                   f"(empty {empty}, other {other})")
    finally:
        tx.stop(); rx.stop(); time.sleep(0.2)


def phase_slave_answer(rep, calls=25, period=0.03):
    call, callp = make_bridge(0, master=True)
    answer, answerp = make_bridge(1, master=False)
    call.start(); answer.start(); time.sleep(0.3)
    payload = bytes.fromhex("11 22 33 44")
    answerp.feed(protocol.pack_slave_table())
    answerp.feed(protocol.pack_slave_write(0x30, payload, True, 0, 0x02))
    answer._flush_slave_table()
    time.sleep(0.1)
    try:
        callp.take()
        measured = calls + WARMUP
        for i in range(measured):
            callp.feed(header_request(0x30))
            time.sleep(period)
        time.sleep(0.35)
        ok, empty, other = count(callp.take(), 0x30, payload)
        # The first WARMUP answers are lost to the slave's baud sync.
        rep.expect("0x30 answered after warm-up", ok, calls,
                   f"(warm-up {WARMUP}, empty {empty}, other {other})")
    finally:
        call.stop(); answer.stop(); time.sleep(0.2)


def phase_two_way(rep, cycles=400, period=0.02):
    master, masterp = make_bridge(0, master=True)
    slave, slavep = make_bridge(1, master=False)
    master.start(); slave.start(); time.sleep(0.3)
    payload_a = bytes.fromhex("22 00 0F 00 35 88 20 00")
    payload_b = bytes.fromhex("37 22 00 00 00 00")
    answer = bytes.fromhex("11 22 33 44")
    slavep.feed(protocol.pack_slave_table())
    slavep.feed(protocol.pack_slave_write(0x1A, payload_b, True, 0, 0x02))
    slave._flush_slave_table()
    time.sleep(0.1)
    try:
        masterp.take(); slavep.take()
        for _ in range(cycles):
            masterp.feed(data_record(0x24, payload_a))   # master writes 0x24
            masterp.feed(header_request(0x1A))           # master calls 0x1A
            time.sleep(period)
        time.sleep(0.4)
        master_frames = masterp.take()
        slave_frames = slavep.take()
        # The master's own write is not echoed back to it, so it is counted on
        # the slave side; the answer to its call is counted on the master side.
        ok24 = sum(1 for f in slave_frames if f.kind is protocol.Kind.LIN_DATA
                   and f.id == 0x24 and f.data == payload_a)
        ok1a = sum(1 for f in master_frames if f.kind is protocol.Kind.LIN_DATA
                   and f.id == 0x1A and f.data == payload_b)
        empty = sum(1 for f in master_frames if f.kind is protocol.Kind.LIN_DATA
                    and not f.data)
        rep.expect("0x24 written by master (seen by slave)", ok24,
                   int(cycles * 0.95))
        rep.expect("0x1A answered by slave (seen by master)", ok1a,
                   int(cycles * 0.90))
        print(f"    empty frames after warm-up: {max(0, empty - WARMUP)}", flush=True)
        if empty > WARMUP + 3:
            rep.problems.append(f"two-way: {empty - WARMUP} empty frames")
    finally:
        master.stop(); slave.stop(); time.sleep(0.2)


def phase_both_master(rep, cycles=300):
    a, ap = make_bridge(0, master=True)
    b, bp = make_bridge(1, master=True)
    a.start(); b.start(); time.sleep(0.3)
    pa = bytes.fromhex("22 00 0F 00 35 88 20 00")
    pb = bytes.fromhex("37 22 00 00 00 00")
    try:
        ap.take(); bp.take()
        for _ in range(cycles):
            ap.feed(data_record(0x24, pa))
            time.sleep(0.01)
            bp.feed(data_record(0x1A, pb))
            time.sleep(0.01)
        time.sleep(0.4)
        ok_b, empty_b, _ = count(bp.take(), 0x24, pa)
        ok_a, empty_a, _ = count(ap.take(), 0x1A, pb)
        msg = (f"both-master: LIN1 saw {ok_b}/{cycles} (empty {empty_b}), "
               f"LIN0 saw {ok_a}/{cycles} (empty {empty_a})")
        rep.info.append(msg)
        print(f"    info (dual master is not a valid LIN bus): {msg}", flush=True)
    finally:
        a.stop(); b.stop(); time.sleep(0.2)


def main() -> int:
    rep = Report()
    print("both channels wired together, 19200 bps, enhanced checksum", flush=True)

    print("\n[1] LIN0 master -> LIN1 slave", flush=True)
    phase_send(rep, True, False, 0x24, bytes.fromhex("22 00 0F 00 35 88 20 00"))

    print("\n[2] LIN1 master -> LIN0 slave", flush=True)
    # phase_send always drives LIN0; phase 2 needs the mirror direction.
    tx, txp = make_bridge(1, True)
    rx, rxp = make_bridge(0, False)
    tx.start(); rx.start(); time.sleep(0.3)
    try:
        rxp.take()
        payload = bytes.fromhex("37 22 00 00 00 00")
        for _ in range(50):
            txp.feed(data_record(0x1A, payload))
            time.sleep(0.02)
        time.sleep(0.35)
        ok, empty, other = count(rxp.take(), 0x1A, payload)
        rep.expect("0x1A delivered (mirrored)", ok, 49, f"(empty {empty}, other {other})")
    finally:
        tx.stop(); rx.stop(); time.sleep(0.2)

    print("\n[3] slave response (从写): LIN0 calls 0x30, LIN1 answers", flush=True)
    phase_slave_answer(rep)

    print("\n[4] realistic two-way: master writes 0x24, calls 0x1A", flush=True)
    phase_two_way(rep)

    print("\n[5] both channels as master (invalid LIN topology, informational)", flush=True)
    phase_both_master(rep)

    print(flush=True)
    for line in rep.info:
        print("INFO:", line, flush=True)
    if rep.problems:
        print("PROBLEMS:", flush=True)
        for p in rep.problems:
            print("  -", p, flush=True)
        return 1
    print("ALL PHASES PASSED", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
