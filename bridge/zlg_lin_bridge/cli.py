"""Command-line version of the bridge (useful for testing / headless PCs)."""

from __future__ import annotations

import argparse
import signal
import sys
import time
from pathlib import Path

from . import protocol, vport
from .bridge import Bridge, BridgeConfig, PyserialTransport
from .zlg_backend import active_channels, pick_active_channel, probe_channels


def list_ports() -> None:
    try:
        from serial.tools import list_ports as lp
    except Exception as exc:
        print(f"pyserial is not installed: {exc}")
        return
    ports = {p.device: p for p in lp.comports()}
    for number in vport.system_ports():
        ports.setdefault(f"COM{number}", None)
    if not ports:
        print("No COM ports found.")
        return
    for name in sorted(ports, key=lambda p: int(p[3:]) if p[3:].isdigit() else 9999):
        info = ports[name]
        extra = f"{info.description}  [{info.hwid}]" if info else "(com0com virtual port)"
        print(f"{name:10}  {extra}")
    pairs = vport.list_pairs()
    if pairs:
        print("\ncom0com pairs:")
        for pair in pairs:
            print(f"  {pair}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CAN_LIN_Tool <-> ZLG USBCANFD LIN bridge")
    parser.add_argument("--sdk-dir", default=str(Path(__file__).resolve().parents[2] / "docs" / "python"),
                        help="directory containing zlgcan.py, zlgcan.dll and kerneldlls")
    parser.add_argument("--port", help="bridge-side virtual COM port, e.g. COM11")
    parser.add_argument("--channel", default="0", choices=["auto", "0", "1"],
                        help="ZLG LIN channel (default 0). 'auto' probes LIN0/LIN1; "
                             "it refuses to guess when both carry traffic")
    parser.add_argument("--baud", type=int, default=19200, help="LIN baud")
    parser.add_argument("--slave", action="store_true", help="start as LIN slave")
    parser.add_argument("--classic", action="store_true", help="use classic checksum")
    parser.add_argument("--echo-tx", action="store_true", help="echo TX data frames to the app")
    parser.add_argument("--raw", action="store_true", help="log raw serial bytes")
    parser.add_argument("--list-ports", action="store_true", help="list COM ports and exit")
    parser.add_argument("--detect-channel", action="store_true",
                        help="probe LIN0/LIN1 for traffic and exit")
    args = parser.parse_args(argv)

    def log(level: str, text: str) -> None:
        print(f"[{level.upper():5}] {text}", flush=True)

    checksum = protocol.STATUS_CLASSIC if args.classic else protocol.STATUS_ENHANCED

    if args.list_ports:
        list_ports()
        return 0

    if args.detect_channel:
        results = probe_channels(args.sdk_dir, baud=args.baud, checksum=checksum,
                                 log=log)
        for result in results:
            print("  " + result.summary())
        busy = active_channels(results)
        if not busy:
            print("active channel: none")
        elif len(busy) > 1:
            print(f"active channel: ambiguous {busy} - choose --channel 0|1")
        else:
            print(f"active channel: LIN{busy[0]}")
        return 0

    if not args.port:
        parser.error("--port is required unless --list-ports/--detect-channel is used")

    channel = args.channel
    if channel == "auto":
        results = probe_channels(args.sdk_dir, baud=args.baud, checksum=checksum,
                                 log=log)
        busy = active_channels(results)
        if not busy:
            log("warn", "no LIN traffic found - defaulting to LIN0")
            channel = "0"
        elif len(busy) > 1:
            picked = pick_active_channel(results, default=0)
            log("warn", f"traffic on LIN{busy} - guessing LIN{picked}; "
                        "pass --channel 0|1 to be sure")
            channel = str(picked)
        else:
            channel = str(busy[0])
        log("info", f"auto-detected channel: LIN{channel}")

    cfg = BridgeConfig(
        sdk_dir=args.sdk_dir,
        serial_port=args.port,
        zlg_channel=int(channel),
        lin_baud=args.baud,
        master=not args.slave,
        checksum=checksum,
        echo_tx_frames=args.echo_tx,
        log_raw=args.raw,
    )

    bridge = Bridge(cfg, serial_port=PyserialTransport(cfg.serial_port, cfg.serial_baud),
                    log=log)
    try:
        bridge.start()
    except Exception as exc:
        log("error", str(exc))
        return 2

    stop = {"flag": False}

    def on_signal(signum, frame):
        stop["flag"] = True

    signal.signal(signal.SIGINT, on_signal)
    signal.signal(signal.SIGTERM, on_signal)
    log("info", "Bridge running. Press Ctrl+C to stop.")
    try:
        while not stop["flag"]:
            time.sleep(0.2)
    finally:
        bridge.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
