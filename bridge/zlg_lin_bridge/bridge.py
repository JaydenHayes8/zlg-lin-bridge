"""The protocol bridge: virtual COM records <-> ZLG LIN API."""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Callable, Optional, Protocol

from . import protocol
from .zlg_backend import LinMessage, ZlgError, ZlgLinBackend

#: ``BridgeConfig.zlg_channel`` value that asks the caller to probe both LIN
#: channels before starting (see ``zlg_backend.probe_channels``).
AUTO_CHANNEL = -1
#: ``BridgeConfig.zlg_channel`` value that means "run LIN0 and LIN1 together"
#: (the GUI expands this into two :class:`Bridge` instances).
BOTH_CHANNELS = -2

#: Seconds to wait after ``04 02 03`` before applying the slave-response table.
#: The tool sends the whole table in one burst; a delete sends no entries at
#: all, so the flush timer is what makes "clear 从写" work.
SLAVE_TABLE_SETTLE = 0.25

#: A read that returns this many bytes (the serial buffer size) is treated as
#: the start of the tool's one-off configuration dump rather than as records.
#: Real LIN records are 13-22 bytes and arrive one or two at a time.
CONFIG_BLOCK_SIZE = 256

#: Seconds between a master's one-shot write and releasing the publish again.
#: Long enough for the frame to leave the device (the TX echo arrives within
#: ~7 ms), short enough that the U200 is not seen as a responder for the next
#: call of the same id.  A 20 Hz sender must not collide with it - the release
#: is guarded by a generation counter anyway.
PUBLISH_RELEASE_DELAY = 0.02


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

@dataclass
class BridgeConfig:
    sdk_dir: str = ""
    serial_port: str = ""
    serial_baud: int = 115200
    zlg_device_type: int = 41          # ZCAN_USBCANFD_200U
    zlg_device_index: int = 0
    zlg_channel: int = 0               # LIN0 / LIN1, AUTO_CHANNEL to probe
    lin_baud: int = 19200
    master: bool = True
    checksum: int = protocol.STATUS_ENHANCED
    tx_pid_mode: str = "full"          # "full" or "id"
    echo_tx_frames: bool = False
    log_raw: bool = False
    trace_path: str = ""               # append APP/RX records to this file
    save_path: str = ""
    vport_auto: bool = True            # create a com0com pair on start
    vport_keep: bool = False           # leave the pair installed after stop
    vport_base: int = 40               # first COM number to try for new pairs
    language: str = "zh"               # GUI language: "zh" or "en"

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "BridgeConfig":
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in data.items() if k in known})

    @classmethod
    def load(cls, path: str | Path) -> "BridgeConfig":
        p = Path(path)
        if not p.exists():
            return cls()
        return cls.from_dict(json.loads(p.read_text(encoding="utf-8")))

    def save(self, path: str | Path) -> None:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2),
                     encoding="utf-8")


# ---------------------------------------------------------------------------
# Transport / backend abstractions (for tests without hardware)
# ---------------------------------------------------------------------------

class SerialTransport(Protocol):
    def open(self) -> None: ...
    def close(self) -> None: ...
    def read(self, size: int = 256) -> bytes: ...
    def write(self, data: bytes) -> int: ...
    @property
    def is_open(self) -> bool: ...


class PyserialTransport:
    def __init__(self, port: str, baud: int = 115200, timeout: float = 0.05) -> None:
        self.port = port
        self.baud = baud
        self.timeout = timeout
        self._ser = None

    def open(self) -> None:
        import serial  # pyserial
        # The app side may be closed (nobody drains the null-modem pair), so a
        # short write timeout keeps the receive loop responsive instead of
        # blocking for a full second on every frame.
        self._ser = serial.Serial(self.port, self.baud, timeout=self.timeout,
                                  write_timeout=0.2)
        self._ser.reset_input_buffer()
        self._ser.reset_output_buffer()

    def close(self) -> None:
        if self._ser:
            try:
                self._ser.close()
            finally:
                self._ser = None

    def read(self, size: int = 256) -> bytes:
        if not self._ser:
            return b""
        try:
            return self._ser.read(size)
        except Exception:
            return b""

    def write(self, data: bytes) -> int:
        if not self._ser:
            return 0
        try:
            return int(self._ser.write(data))
        except Exception:
            return -1                      # caller counts this as a drop

    @property
    def is_open(self) -> bool:
        return bool(self._ser and self._ser.is_open)


class LinBackend(Protocol):
    def open_device(self): ...
    def close_device(self) -> None: ...
    def start(self, master: bool, baud: int, checksum_mode: int) -> None: ...
    def stop(self) -> None: ...
    def send_header(self, frame_id: int) -> None: ...
    def send_data(self, frame_id: int, data: bytes, checksum_mode: Optional[int] = None) -> None: ...
    def set_publish(self, frame_id: int, data: bytes, checksum_mode: Optional[int] = None) -> None: ...
    def clear_publish(self, frame_id: int) -> None: ...
    def start_receive_thread(self, callback: Callable[[LinMessage], None]) -> None: ...
    def stop_receive_thread(self) -> None: ...
    @property
    def is_started(self) -> bool: ...


# ---------------------------------------------------------------------------
# Bridge
# ---------------------------------------------------------------------------

class Bridge:
    def __init__(self, config: BridgeConfig,
                 zlg: Optional[LinBackend] = None,
                 serial_port: Optional[SerialTransport] = None,
                 log: Optional[Callable[[str, str], None]] = None) -> None:
        self.config = config
        self._zlg = zlg
        self._serial = serial_port or PyserialTransport(config.serial_port, config.serial_baud)
        self._emit = log or (lambda level, text: None)
        self._log_state: tuple[str, float, int] = ("", 0.0, 0)
        self._parser = protocol.StreamParser()
        self._reader: Optional[threading.Thread] = None
        self._running = False
        self._serial_lock = threading.RLock()
        self._publishes: dict[int, tuple[bytes, int]] = {}
        self._trace_file = None
        self._trace_lock = threading.Lock()
        self._can_notice = False
        self._slave_stage: Optional[dict[int, tuple[bytes, int]]] = None
        self._slave_timer: Optional[threading.Timer] = None
        self._slave_ids: set[int] = set()
        self._last_reported: dict[int, float] = {}
        self._publish_gen: dict[int, int] = {}
        self._skip_bulk = False
        self.stats = {
            "app_frames": 0, "lin_tx": 0, "lin_rx": 0, "errors": 0,
            "can_ignored": 0, "unknown": 0, "app_dropped": 0,
            "checksum_mismatch": 0, "length_fixed": 0, "lin_headers": 0,
        }

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def start(self) -> None:
        if self._running:
            return
        if not self.config.serial_port:
            raise ValueError("No bridge COM port selected")
        self._serial.open()
        self._log("info", f"Serial port {self.config.serial_port} opened")
        if self.config.trace_path:
            try:
                # One file per channel: two Bridge instances in "both" mode
                # would otherwise truncate each other's trace.
                path = Path(self.config.trace_path)
                path = path.with_name(
                    f"{path.stem}_lin{self.config.zlg_channel}{path.suffix}")
                path.parent.mkdir(parents=True, exist_ok=True)
                self._trace_file = open(path, "w", encoding="utf-8")
                self._log("info", f"Trace file: {path}")
                self._trace("--", f"start LIN{self.config.zlg_channel} "
                                  f"{self.config.lin_baud} bps "
                                  f"{'master' if self.config.master else 'slave'}")
            except Exception as exc:
                self._trace_file = None
                self._log("warn", f"Cannot open trace file: {exc}")
        try:
            self._zlg = self._zlg or ZlgLinBackend(
                self.config.sdk_dir,
                device_type=self.config.zlg_device_type,
                device_index=self.config.zlg_device_index,
                channel=self.config.zlg_channel,
                tx_pid_mode=self.config.tx_pid_mode,
            )
            info = self._zlg.open_device()
            summary = info.summary() if hasattr(info, "summary") else str(info)
            self._log("info", f"ZLG device: {summary}")
            self._zlg.start(self.config.master, self.config.lin_baud,
                            self.config.checksum)
            self._log("info", f"LIN{self.config.zlg_channel} started: "
                              f"{'master' if self.config.master else 'slave'}, "
                              f"{self.config.lin_baud} bps, checksum "
                              f"{'enhanced' if self.config.checksum == 2 else 'classic'}")
            resistance = getattr(self._zlg, "resistance_ok", None)
            if resistance is False:
                self._log("warn", "Internal 1k LIN pull-up could not be enabled; "
                                  "the device may receive but never transmit.")
            elif resistance:
                self._log("info", "Internal 1k LIN pull-up enabled")
            if not self.config.master:
                self._log("info", "Slave mode: frames are only sent as answers to "
                                  "headers the master requests.")
        except Exception:
            self._serial.close()
            if self._zlg is not None:
                try:
                    self._zlg.close_device()
                except Exception:
                    pass
            raise

        self._running = True
        self._zlg.start_receive_thread(self._on_zlg_message)
        self._reader = threading.Thread(target=self._read_loop, name="serial-reader",
                                        daemon=True)
        self._reader.start()

    def stop(self) -> None:
        self._running = False
        if self._slave_timer is not None:
            self._slave_timer.cancel()
            self._slave_timer = None
        self._slave_stage = None
        if self._reader:
            self._reader.join(timeout=2.0)
            self._reader = None
        if self._zlg:
            try:
                self._zlg.stop_receive_thread()
            except Exception:
                pass
            try:
                self._zlg.stop()
            except Exception:
                pass
            try:
                self._zlg.close_device()
            except Exception:
                pass
        self._serial.close()
        self._parser.reset()
        if self._trace_file is not None:
            with self._trace_lock:
                try:
                    self._trace_file.close()
                except Exception:
                    pass
                self._trace_file = None
        self._log("info", "Bridge stopped")

    @property
    def running(self) -> bool:
        return self._running

    # ------------------------------------------------------------------
    # Serial reader
    # ------------------------------------------------------------------

    def _read_loop(self) -> None:
        while self._running:
            try:
                chunk = self._serial.read(256)
            except Exception as exc:
                if self._running:
                    self._log("error", f"Serial read failed: {exc}")
                break
            if self._skip_bulk:
                # Inside the tool's configuration dump: keep discarding until
                # the line goes quiet, otherwise its tail would leave the
                # record parser misaligned for the rest of the session.
                self._parser.reset()
                if not chunk:
                    self._skip_bulk = False
                continue
            if not chunk:
                continue
            if len(chunk) >= CONFIG_BLOCK_SIZE:
                self._skip_bulk = True
                self._parser.reset()
                self._log("info", f"Skipping a {len(chunk)}+ byte configuration "
                                  "block sent by the tool on connect")
                continue
            if self.config.log_raw:
                self._log("raw", f"APP> {chunk.hex(' ')}")
            for frame in self._parser.feed(chunk):
                self.stats["app_frames"] += 1
                self._trace("APP", f"{frame.kind.value:15} {frame.raw.hex(' ')}")
                try:
                    self._handle_app_frame(frame)
                except Exception as exc:
                    self.stats["errors"] += 1
                    self._log("error", f"Handle {frame.kind.value} failed: {exc}")
        self._running = False

    # ------------------------------------------------------------------
    # Application -> ZLG
    # ------------------------------------------------------------------

    def _handle_app_frame(self, frame: protocol.Frame) -> None:
        if frame.kind == protocol.Kind.LIN_MODE:
            self._apply_mode(frame.master)
        elif frame.kind == protocol.Kind.LIN_BAUD:
            self._apply_baud(frame.baud)
        elif frame.kind == protocol.Kind.SAVE:
            self._log("info", "Application requested save configuration")
            if self.config.save_path:
                try:
                    self.config.save(self.config.save_path)
                except Exception as exc:
                    self._log("error", f"Save config failed: {exc}")
        elif frame.kind == protocol.Kind.LIN_DATA:
            self._handle_lin_data(frame)
        elif frame.kind == protocol.Kind.LIN_HEADER:
            self._handle_lin_header(frame)
        elif frame.kind == protocol.Kind.LIN_SLAVE_WRITE:
            self._handle_slave_write(frame)
        elif frame.kind == protocol.Kind.LIN_SLAVE_TABLE:
            self._handle_slave_table(frame)
        elif frame.kind == protocol.Kind.CAN:
            self.stats["can_ignored"] += 1
            if not self._can_notice:
                self._can_notice = True
                self._log("warn", "CAN records are not translated by this bridge; "
                                  "only LIN is supported.")
        elif frame.kind == protocol.Kind.CAN_BAUD or frame.kind == protocol.Kind.CAN_TERMINATION:
            self._log("debug", f"Ignored CAN setting {frame.kind.value}")
        else:
            self.stats["unknown"] += 1
            self._log("warn", f"Unknown record: {frame.raw.hex(' ')}")

    def _handle_lin_data(self, frame: protocol.Frame) -> None:
        frame_id = frame.id
        data = bytes(frame.data)
        checksum_mode = frame.status if frame.status in (1, 2) else None
        if not data:
            if self.config.master:
                # Zero-length data record = header-only request.
                self._handle_lin_header(frame)
            else:
                # The tool clears a slave response by sending an empty data
                # record; without this the device would keep answering with
                # the previous payload forever.
                self._clear_publish(frame_id, "empty data record")
            return
        if self.config.master:
            # A master "send" is a one-shot write: publish the payload, send
            # the header, then release the id again.  Keeping the publish made
            # the U200 a permanent responder for that id, so it fought with the
            # real node on the bus and every later call ended in stage=4.
            gen = self._begin_publish(frame_id)
            self._zlg.send_data(frame_id, data, checksum_mode)
            self._schedule_publish_release(frame_id, gen)
            self._mark_reported(frame_id)
            self.stats["lin_tx"] += 1
            self._trace("TX", f"id=0x{frame_id:02X} {data.hex(' ')}")
            self._log("tx", f"LIN TX  ID 0x{frame_id:02X}  {data.hex(' ').upper()}")
        else:
            self._publishes[frame_id] = (data, checksum_mode or self.config.checksum)
            self._zlg.set_publish(frame_id, data, checksum_mode)
            self._log("tx", f"LIN slave publish ID 0x{frame_id:02X}  {data.hex(' ').upper()}")

    def _clear_publish(self, frame_id: int, reason: str) -> None:
        """Stop answering a frame id and forget the cached payload."""
        self._publishes.pop(frame_id, None)
        self._slave_ids.discard(frame_id)
        try:
            self._zlg.clear_publish(frame_id)
        except Exception as exc:
            self._log("error", f"Clear ID 0x{frame_id:02X} failed: {exc}")
            return
        self._log("info", f"Slave response OFF ID 0x{frame_id:02X} ({reason})")

    def clear_publishes(self) -> list[int]:
        """Drop every slave response (GUI button / manual escape hatch)."""
        ids = sorted(self._publishes)
        for frame_id in ids:
            self._clear_publish(frame_id, "manual clear")
        if not ids:
            self._log("info", "No slave responses to clear")
        return ids

    def _handle_lin_header(self, frame: protocol.Frame) -> None:
        if not self.config.master:
            self._log("warn", "Header request ignored in slave mode")
            return
        # Do NOT report the header to the tool here: the device reports every
        # transaction itself (data when something answers, an error when not),
        # and synthesising one as well made the tool show two Header rows per
        # call.
        self._zlg.send_header(frame.id)
        self.stats["lin_tx"] += 1
        self._trace("TX", f"header 0x{frame.id:02X}")
        self._log("tx", f"LIN header ID 0x{frame.id:02X} (PID 0x{protocol.make_pid(frame.id):02X})")

    def _handle_slave_write(self, frame: protocol.Frame) -> None:
        if frame.enable and frame.data:
            checksum_mode = frame.status if frame.status in (1, 2) else self.config.checksum
            if self._slave_stage is not None:
                # Part of a table download - apply once the burst ends.
                self._slave_stage[frame.id] = (bytes(frame.data), checksum_mode)
                self._log("info", f"Slave response staged ID 0x{frame.id:02X}  "
                                  f"{frame.data.hex(' ').upper()}")
                return
            self._publishes[frame.id] = (bytes(frame.data), checksum_mode)
            self._slave_ids.add(frame.id)
            self._zlg.set_publish(frame.id, frame.data, checksum_mode)
            self._log("info", f"Slave response ON  ID 0x{frame.id:02X}  "
                              f"{frame.data.hex(' ').upper()}")
        else:
            self._clear_publish(frame.id, "slave write off")

    # ------------------------------------------------------------------
    # Slave response table (04 02 03 ...)
    # ------------------------------------------------------------------

    def _handle_slave_table(self, frame: protocol.Frame) -> None:
        """The tool is downloading its 从写 table.

        Every add / change / delete starts a new download: one
        ``04 02 03`` record followed by the entries that survived.  A delete
        therefore arrives as a download with *no* entries, so the table can
        only be applied once the burst has finished - hence the short timer.
        """
        self._slave_stage = {}
        if self._slave_timer is not None:
            self._slave_timer.cancel()
        self._slave_timer = threading.Timer(SLAVE_TABLE_SETTLE, self._flush_slave_table)
        self._slave_timer.daemon = True
        self._slave_timer.start()
        self._log("debug", "Slave response table download started")

    def _flush_slave_table(self) -> None:
        stage, self._slave_stage = self._slave_stage, None
        self._slave_timer = None
        if stage is None:
            return
        self._slave_ids = set(stage)
        for frame_id in sorted(self._publishes):
            if frame_id not in stage:
                self._clear_publish(frame_id, "not in the new slave table")
        for frame_id, (data, checksum_mode) in sorted(stage.items()):
            if self._publishes.get(frame_id) == (data, checksum_mode):
                continue
            try:
                self._zlg.set_publish(frame_id, data, checksum_mode)
            except Exception as exc:
                self._log("error", f"Slave response ID 0x{frame_id:02X} failed: {exc}")
                continue
            self._publishes[frame_id] = (data, checksum_mode)
            self._log("info", f"Slave response ON  ID 0x{frame_id:02X}  "
                              f"{data.hex(' ').upper()}")
        if not stage:
            self._log("info", "Slave response table is empty - all responses off")

    def _apply_mode(self, master: bool) -> None:
        if master == self.config.master:
            return
        self.config.master = master
        self._publishes.clear()
        self._slave_ids.clear()
        self._log("info", f"LIN mode -> {'master' if master else 'slave'}")
        self._restart_lin()

    def _apply_baud(self, baud: int) -> None:
        if not baud or baud == self.config.lin_baud:
            return
        self.config.lin_baud = int(baud)
        self._log("info", f"LIN baud -> {baud}")
        self._restart_lin()

    def _restart_lin(self) -> None:
        if not self._running or self._zlg is None:
            return
        self._log("info", "Restarting LIN channel with new settings...")
        self._zlg.stop_receive_thread()
        self._zlg.stop()
        self._zlg.start(self.config.master, self.config.lin_baud, self.config.checksum)
        # Re-apply slave responses / last published data.
        for frame_id, (data, chk) in list(self._publishes.items()):
            try:
                self._zlg.set_publish(frame_id, data, chk)
            except Exception as exc:
                self._log("warn", f"Re-apply ID 0x{frame_id:02X} failed: {exc}")
        self._zlg.start_receive_thread(self._on_zlg_message)
        self._log("info", "LIN channel restarted")

    # ------------------------------------------------------------------
    # ZLG -> application
    # ------------------------------------------------------------------

    def _on_zlg_message(self, msg: LinMessage) -> None:
        if msg.kind == "backend_error":
            self.stats["errors"] += 1
            self._log("error", f"ZLG receive error: {msg.data.decode('utf-8', 'replace')}")
            return
        if msg.kind == "data":
            self.stats["lin_rx"] += 1
            self._trace("RX", f"id=0x{msg.frame_id:02X} dir={msg.direction} "
                              f"{msg.data.hex(' ')} crc=0x{msg.checksum:02X} "
                              f"status=0x{msg.status:02X}")
            if msg.direction == 1 and not self.config.echo_tx_frames:
                # Our own transmission.  Drop it unless it is a slave response
                # we published ourselves - the tool then shows the answer as a
                # "接收" row, which is what the user expects.
                if not self._is_slave_response(msg.frame_id):
                    self._log("debug", f"LIN TX echo ID 0x{msg.frame_id:02X} (suppressed)")
                    return
            if not msg.data:
                # No payload from the device.
                if self._is_slave_response(msg.frame_id):
                    # Our own slave response is reported back with no data;
                    # show it as the "接收" frame the tool expects, using the
                    # payload we published for that id.
                    published = self._publishes.get(msg.frame_id)
                    if published is not None:
                        data, mode = published
                        checksum = protocol.lin_checksum(
                            protocol.make_pid(msg.frame_id), data,
                            enhanced=(mode != protocol.STATUS_CLASSIC))
                        self._write(protocol.pack_lin_data(
                            msg.frame_id, data, checksum, mode))
                        self._mark_reported(msg.frame_id)
                        self._log("rx", f"LIN slave response ID 0x{msg.frame_id:02X}  "
                                        f"{data.hex(' ').upper()}  CRC 0x{checksum:02X}")
                        return
                # Header with no responder: zero-length record + status 0x03.
                # The tool renders that as "Header" (records starting with
                # 0x03 are its own "send a header" request format and are
                # ignored when they come back).
                self.stats["lin_headers"] += 1
                self._write(protocol.pack_lin_data(
                    msg.frame_id, b"", status=protocol.STATUS_HEADER))
                self._mark_reported(msg.frame_id)
                self._log("rx", f"LIN header ID 0x{msg.frame_id:02X}  (no response)")
                return
            data, checksum, status = self._checksum_for(msg)
            self._write(protocol.pack_lin_data(
                msg.frame_id, data, checksum, status))
            self._mark_reported(msg.frame_id)
            direction = "TX" if msg.direction else "RX"
            self._log("rx", f"LIN {direction} ID 0x{msg.frame_id:02X}  "
                            f"{data.hex(' ').upper()}  CRC 0x{checksum:02X}")
        elif msg.kind == "error":
            self.stats["errors"] += 1
            self._trace("ERR", f"id=0x{msg.frame_id:02X} stage={msg.err_stage} "
                               f"reason={msg.err_reason}")
            if self._recently_reported(msg.frame_id):
                # The device reports an error right after a frame we already
                # showed (typically after its own transmission).  Forwarding
                # the error payload produced 1 byte garbage rows in the tool.
                self._log("debug", f"LIN error ID 0x{msg.frame_id:02X} "
                                   f"stage={msg.err_stage} ignored (frame already shown)")
                return
            if self._is_slave_response(msg.frame_id):
                published = self._publishes.get(msg.frame_id)
                if published is not None:
                    data, mode = published
                    checksum = protocol.lin_checksum(
                        protocol.make_pid(msg.frame_id), data,
                        enhanced=(mode != protocol.STATUS_CLASSIC))
                    self._write(protocol.pack_lin_data(
                        msg.frame_id, data, checksum, mode))
                    self._mark_reported(msg.frame_id)
                    self._log("rx", f"LIN slave response ID 0x{msg.frame_id:02X}  "
                                    f"{data.hex(' ').upper()}")
                    return
            # An error payload is stale buffer content, never real data.  What
            # the tool expects here is a Header row (nobody answered).
            self.stats["lin_headers"] += 1
            self._write(protocol.pack_lin_data(
                msg.frame_id, b"", status=protocol.STATUS_HEADER))
            self._mark_reported(msg.frame_id)
            self._log("rx", f"LIN header ID 0x{msg.frame_id:02X}  "
                            f"(stage={msg.err_stage} reason={msg.err_reason})")
        elif msg.kind == "event":
            self._log("info", f"LIN event type={msg.event_type} "
                              f"ts={msg.timestamp_us}us")
        else:
            self._log("debug", f"ZLG message {msg}")

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _log(self, level: str, text: str) -> None:
        """Emit a log line, collapsing identical repeats.

        A LIN bus with a missing or duplicated responder reports the same
        error tens of times per second; without this the log is unusable.
        Repeats are summarised instead of printed one by one.
        """
        now = time.time()
        last_text, last_time, count = self._log_state
        if text == last_text and now - last_time < 5.0:
            self._log_state = (last_text, last_time, count + 1)
            return
        if count > 1:
            self._emit(level, f"{last_text}  (x{count})")
        self._log_state = (text, now, 1)
        self._emit(level, text)

    def _begin_publish(self, frame_id: int) -> int:
        """Claim a new generation *before* publishing.

        The release timer compares generations, so the counter must be bumped
        before the publish is written - otherwise a timer from the previous
        cycle still sees its own generation and clears the payload between
        ``set_publish`` and ``send_header``, producing a header-only frame.
        """
        generation = self._publish_gen.get(frame_id, 0) + 1
        self._publish_gen[frame_id] = generation
        return generation

    def _schedule_publish_release(self, frame_id: int, generation: int) -> None:
        """Drop a one-shot master publish shortly after it was transmitted."""
        timer = threading.Timer(PUBLISH_RELEASE_DELAY, self._release_publish,
                                args=(frame_id, generation))
        timer.daemon = True
        timer.start()

    def _release_publish(self, frame_id: int, generation: int) -> None:
        if self._publish_gen.get(frame_id) != generation:
            return                      # superseded by a newer publish
        if not self._running or self._zlg is None:
            return
        try:
            self._zlg.clear_publish(frame_id)
        except Exception as exc:
            self._log("debug", f"Release publish 0x{frame_id:02X} failed: {exc}")

    def _is_slave_response(self, frame_id: int) -> bool:
        """True when ``frame_id`` is answered by a 从写 entry of this bridge."""
        if not self.config.master:
            return frame_id in self._publishes
        return frame_id in self._slave_ids

    def _mark_reported(self, frame_id: int) -> None:
        """Remember that this transaction was already shown to the tool."""
        self._last_reported[frame_id] = time.time()

    def _recently_reported(self, frame_id: int) -> bool:
        """True when the same transaction was shown a moment ago."""
        return (time.time() - self._last_reported.get(frame_id, 0.0)) < 0.04

    def _checksum_for(self, msg: LinMessage) -> tuple[bytes, int, int]:
        """Return ``(data, checksum, status)`` to send to the application.

        The device's own checksum is passed through untouched, exactly like a
        real adapter does.  CAN_LIN_Tool verifies every frame against the
        length configured for that id in its own frame table, so recomputing
        the value here (over the 8 bytes the device reports) is what made it
        report a different checksum than the reference adapter.

        Only when the device reports no checksum at all is one computed, using
        the mode configured in the GUI.
        """
        data = bytes(msg.data)[:8]
        pid = protocol.make_pid(msg.frame_id)
        crc = int(msg.checksum)
        if crc:
            if not self._checksum_matches_any_length(pid, data, crc):
                self.stats["checksum_mismatch"] += 1
            return data, crc, self.config.checksum
        self.stats["checksum_mismatch"] += 1
        checksum = protocol.lin_checksum(
            pid, data, enhanced=(self.config.checksum != protocol.STATUS_CLASSIC))
        return data, checksum, self.config.checksum

    @staticmethod
    def _checksum_matches_any_length(pid: int, data: bytes, crc: int) -> bool:
        """True when ``crc`` validates for some prefix length of ``data``."""
        for length in range(len(data), 0, -1):
            chunk = data[:length]
            if protocol.lin_checksum(pid, chunk, enhanced=True) == crc:
                return True
            if protocol.lin_checksum(pid, chunk, enhanced=False) == crc:
                return True
        return False

    def _write(self, data: bytes) -> None:
        if not data:
            return
        with self._serial_lock:
            try:
                written = self._serial.write(data)
            except Exception as exc:
                self._log("error", f"Serial write failed: {exc}")
                return
            if written == -1:
                self.stats["app_dropped"] += 1
                if self.stats["app_dropped"] == 1:
                    self._log("warn", "App side is not reading its port - "
                                      "frames are being dropped")

    def _trace(self, tag: str, text: str) -> None:
        """Append one line to the optional trace file (debugging aid)."""
        if self._trace_file is None:
            return
        stamp = time.strftime("%H:%M:%S") + f".{int(time.time() * 1000) % 1000:03d}"
        with self._trace_lock:
            if self._trace_file is None:
                return
            try:
                self._trace_file.write(f"{stamp} {tag:3} {text}\n")
                self._trace_file.flush()
            except Exception:
                pass


__all__ = ["Bridge", "BridgeConfig", "SerialTransport", "PyserialTransport",
           "LinBackend", "ZlgError", "AUTO_CHANNEL"]
