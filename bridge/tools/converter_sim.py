"""A stand-in for the CAN_LIN_Tool USB-CDC adapter.

This tool is for *discovering* what CAN_LIN_Tool V6.0 sends on its serial
port when no real adapter is available.  Create a com0com pair (for example
COM10 <-> COM11), start this simulator on COM11, then select COM10 in
CAN_LIN_Tool and click Connect.

Every byte received from the application is printed as hex and, when it
forms a known record, decoded.  The simulator answers LIN data/header
requests with a synthetic header and a synthetic response so that the
application's receive path can be exercised.

Usage:
    python tools/converter_sim.py --port COM11
    python tools/converter_sim.py --port COM11 --record capture.hex
"""

from __future__ import annotations

import argparse
import time
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from zlg_lin_bridge import protocol


def describe(frame: protocol.Frame) -> str:
    if frame.kind == protocol.Kind.LIN_DATA:
        return (f"LIN data  ID=0x{frame.id:02X}  len={len(frame.data)}  "
                f"data={frame.data.hex(' ').upper()}  crc=0x{frame.checksum:02X}  "
                f"status=0x{frame.status:02X}")
    if frame.kind == protocol.Kind.LIN_HEADER:
        return f"LIN header ID=0x{frame.id:02X}"
    if frame.kind == protocol.Kind.LIN_SLAVE_WRITE:
        return (f"slave write ID=0x{frame.id:02X}  enable={frame.enable}  "
                f"data={frame.data.hex(' ').upper()}  crc=0x{frame.checksum:02X}  "
                f"status=0x{frame.status:02X}")
    if frame.kind == protocol.Kind.LIN_BAUD:
        return f"LIN baud {frame.baud}"
    if frame.kind == protocol.Kind.LIN_MODE:
        return f"LIN mode {'master' if frame.master else 'slave'}"
    if frame.kind == protocol.Kind.SAVE:
        return "save configuration"
    if frame.kind == protocol.Kind.CAN_TERMINATION:
        return f"CAN 120 ohm {'on' if frame.enable else 'off'}"
    if frame.kind == protocol.Kind.CAN:
        return f"CAN frame ({len(frame.raw)} bytes)"
    return f"unknown {frame.raw.hex(' ')}"


class Simulator:
    def __init__(self, port: str, baud: int, record: Path | None) -> None:
        import serial
        self.ser = serial.Serial(port, baud, timeout=0.05, write_timeout=1.0)
        self.parser = protocol.StreamParser()
        self.record = record
        self.record_file = open(record, "w", encoding="ascii") if record else None
        self.running = True
        self.slave_responses: dict[int, bytes] = {}

    def close(self) -> None:
        self.running = False
        try:
            self.ser.close()
        finally:
            if self.record_file:
                self.record_file.close()

    def run(self) -> None:
        print(f"Simulator on {self.ser.port} at {self.ser.baudrate} bps. Ctrl+C to stop.")
        try:
            while self.running:
                chunk = self.ser.read(256)
                if not chunk:
                    continue
                if self.record_file:
                    self.record_file.write(chunk.hex(" ") + "\n")
                    self.record_file.flush()
                print(f"APP> {chunk.hex(' ')}", flush=True)
                for frame in self.parser.feed(chunk):
                    print(f"     {describe(frame)}", flush=True)
                    self.handle(frame)
        except KeyboardInterrupt:
            pass
        finally:
            self.close()

    def handle(self, frame: protocol.Frame) -> None:
        if frame.kind == protocol.Kind.LIN_DATA:
            # Echo the header and the data as the real adapter would.
            self.write(protocol.pack_lin_header(frame.id))
            self.write(protocol.pack_lin_data(frame.id, frame.data,
                                              frame.checksum if frame.checksum else None,
                                              frame.status if frame.status in (1, 2) else 0x02))
        elif frame.kind == protocol.Kind.LIN_HEADER:
            self.write(protocol.pack_lin_header(frame.id))
            # If the application configured a slave response, answer after a
            # short delay so the header is seen first.
            if frame.id in self.slave_responses:
                time.sleep(0.02)
                data = self.slave_responses[frame.id]
                self.write(protocol.pack_lin_data(frame.id, data))
        elif frame.kind == protocol.Kind.LIN_SLAVE_WRITE:
            if frame.enable:
                self.slave_responses[frame.id] = frame.data
            else:
                self.slave_responses.pop(frame.id, None)
        elif frame.kind in (protocol.Kind.LIN_MODE, protocol.Kind.LIN_BAUD,
                            protocol.Kind.SAVE, protocol.Kind.CAN_TERMINATION):
            # No acknowledgement is expected by the application.
            pass

    def write(self, data: bytes) -> None:
        self.ser.write(data)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", required=True, help="simulator-side COM port, e.g. COM11")
    parser.add_argument("--baud", type=int, default=115200, help="ignored by USB CDC, kept for symmetry")
    parser.add_argument("--record", help="write all received bytes as hex lines to this file")
    args = parser.parse_args()
    sim = Simulator(args.port, args.baud, Path(args.record) if args.record else None)
    sim.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
