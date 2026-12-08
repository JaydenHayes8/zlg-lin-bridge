"""Thin, thread-safe wrapper around the ZLG zlgcan LIN API.

The vendor Python wrapper (``zlgcan.py``) is loaded from the SDK directory
because ``zlgcan.dll`` resolves its ``kerneldlls`` sub-directory relative to
the current working directory.  The wrapper is intentionally kept small; the
bridge only needs master/slave initialisation, publish/subscribe, header
transmission and LIN reception.
"""

from __future__ import annotations

import ctypes
import importlib.util
import os
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from . import protocol


class ZlgError(RuntimeError):
    pass


#: ``(sdk_dir, device_type, device_index) -> [handle, DeviceInfo, refcount]``
#: One process may run LIN0 and LIN1 at the same time; the vendor DLL is only
#: asked to open the USB device once and both channels share the handle.
_DEVICE_CACHE: dict[tuple, list] = {}
_DEVICE_CACHE_LOCK = threading.Lock()


@dataclass
class DeviceInfo:
    hw_version: str = ""
    fw_version: str = ""
    serial: str = ""
    hw_type: str = ""
    can_num: int = 0

    def summary(self) -> str:
        parts = [f"HW {self.hw_version}", f"FW {self.fw_version}"]
        if self.serial:
            parts.append(f"SN {self.serial}")
        if self.hw_type:
            parts.append(self.hw_type)
        return " | ".join(parts)


@dataclass
class LinMessage:
    kind: str                       # "data", "error", "event"
    channel: int = 0
    frame_id: int = 0
    pid: int = 0
    data: bytes = b""
    checksum: int = 0
    direction: int = 0              # 0 = RX, 1 = TX
    timestamp_us: int = 0
    status: int = protocol.STATUS_ENHANCED
    err_stage: int = 0
    err_reason: int = 0
    event_type: int = 0
    checksum_valid: Optional[bool] = None


class ZlgLinBackend:
    """One ZLG device / one LIN channel."""

    def __init__(self, sdk_dir: str | Path, device_type: int = 41,
                 device_index: int = 0, channel: int = 0,
                 tx_pid_mode: str = "full") -> None:
        self.sdk_dir = Path(sdk_dir).resolve()
        self.device_type = device_type
        self.device_index = device_index
        self.channel = channel
        self.tx_pid_mode = tx_pid_mode

        self._mod = None
        self._z = None
        self._dev = 0
        self._chn = 0
        self._lock = threading.RLock()
        self._running = False
        self._rx_thread: Optional[threading.Thread] = None
        self._master = True
        self._baud = 19200
        self._checksum_mode = protocol.STATUS_ENHANCED
        self.device_info = DeviceInfo()
        #: ``True``/``False`` once :meth:`start` tried the internal 1k pull-up.
        self.resistance_ok: Optional[bool] = None

    # ------------------------------------------------------------------
    # SDK loading / device lifecycle
    # ------------------------------------------------------------------

    def _ensure_sdk(self) -> None:
        if self._mod is not None:
            return
        py = self.sdk_dir / "zlgcan.py"
        dll = self.sdk_dir / "zlgcan.dll"
        if not py.exists() or not dll.exists():
            raise ZlgError(
                f"ZLG SDK not found in {self.sdk_dir}\n"
                "Expected zlgcan.py, zlgcan.dll and kerneldlls\\."
            )
        old_cwd = os.getcwd()
        old_path = os.environ.get("PATH", "")
        os.chdir(self.sdk_dir)
        os.environ["PATH"] = str(self.sdk_dir) + os.pathsep + str(self.sdk_dir / "kerneldlls") + os.pathsep + old_path
        try:
            spec = importlib.util.spec_from_file_location("zlgcan_sdk", py)
            if spec is None or spec.loader is None:
                raise ZlgError(f"Cannot load {py}")
            mod = importlib.util.module_from_spec(spec)
            sys.modules["zlgcan_sdk"] = mod
            spec.loader.exec_module(mod)
            self._mod = mod
            self._z = mod.ZCAN()
            self._configure_dll()
        finally:
            os.chdir(old_cwd)
            os.environ["PATH"] = old_path

    def _configure_dll(self) -> None:
        """Make ctypes use 64-bit safe prototypes for pointer returns.

        The vendor ``zlgcan.py`` does not set ``restype`` for the functions
        that return handles.  ctypes then defaults to ``c_int``, which can
        truncate a 64-bit handle.  The ZLG handles are usually small, but
        setting the correct types costs nothing and avoids a class of
        "works on my machine" bugs.
        """
        dll = getattr(self._z, "_ZCAN__dll")
        m = self._mod
        dll.ZCAN_OpenDevice.argtypes = [ctypes.c_uint, ctypes.c_uint, ctypes.c_uint]
        dll.ZCAN_OpenDevice.restype = ctypes.c_void_p
        dll.ZCAN_CloseDevice.argtypes = [ctypes.c_void_p]
        dll.ZCAN_CloseDevice.restype = ctypes.c_uint
        dll.ZCAN_GetDeviceInf.argtypes = [ctypes.c_void_p, ctypes.POINTER(m.ZCAN_DEVICE_INFO)]
        dll.ZCAN_GetDeviceInf.restype = ctypes.c_uint
        dll.ZCAN_InitLIN.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                     ctypes.POINTER(m.ZCAN_LIN_INIT_CONFIG)]
        dll.ZCAN_InitLIN.restype = ctypes.c_void_p
        dll.ZCAN_StartLIN.argtypes = [ctypes.c_void_p]
        dll.ZCAN_StartLIN.restype = ctypes.c_uint
        dll.ZCAN_ResetLIN.argtypes = [ctypes.c_void_p]
        dll.ZCAN_ResetLIN.restype = ctypes.c_uint
        dll.ZCAN_TransmitLIN.argtypes = [ctypes.c_void_p,
                                         ctypes.POINTER(m.ZCAN_LIN_MSG),
                                         ctypes.c_uint]
        dll.ZCAN_TransmitLIN.restype = ctypes.c_uint
        dll.ZCAN_GetLINReceiveNum.argtypes = [ctypes.c_void_p]
        dll.ZCAN_GetLINReceiveNum.restype = ctypes.c_uint
        dll.ZCAN_ReceiveLIN.argtypes = [ctypes.c_void_p,
                                        ctypes.POINTER(m.ZCAN_LIN_MSG),
                                        ctypes.c_uint, ctypes.c_int]
        dll.ZCAN_ReceiveLIN.restype = ctypes.c_uint
        dll.ZCAN_SetLINPublish.argtypes = [ctypes.c_void_p,
                                           ctypes.POINTER(m.ZCAN_LIN_PUBLISH_CFG),
                                           ctypes.c_uint]
        dll.ZCAN_SetLINPublish.restype = ctypes.c_uint
        dll.ZCAN_SetLINSubscribe.argtypes = [ctypes.c_void_p,
                                             ctypes.POINTER(m.ZCAN_LIN_SUBSCIBE_CFG),
                                             ctypes.c_uint]
        dll.ZCAN_SetLINSubscribe.restype = ctypes.c_uint
        dll.ZCAN_WakeUpLIN.argtypes = [ctypes.c_void_p]
        dll.ZCAN_WakeUpLIN.restype = ctypes.c_uint

    def _sdk_call(self, func, *args, **kwargs):
        """Run a vendor call with the SDK directory as cwd (DLL lookup)."""
        old_cwd = os.getcwd()
        os.chdir(self.sdk_dir)
        try:
            return func(*args, **kwargs)
        finally:
            os.chdir(old_cwd)

    def open_device(self) -> DeviceInfo:
        self._ensure_sdk()
        key = (str(self.sdk_dir), self.device_type, self.device_index)
        with _DEVICE_CACHE_LOCK:
            entry = _DEVICE_CACHE.get(key)
            if entry is not None:
                entry[2] += 1
                with self._lock:
                    self._dev = entry[0]
                    self.device_info = entry[1]
                return entry[1]

            with self._lock:
                dev = self._sdk_call(
                    self._z.OpenDevice, self.device_type, self.device_index, 0
                )
                if not dev:
                    raise ZlgError(
                        "ZLG device not found. Check USB connection, driver and "
                        "device index (USBCANFD-200U = type 41)."
                    )
                self._dev = dev
                info = self._sdk_call(self._z.GetDeviceInf, dev)
                if info is not None:
                    self.device_info = DeviceInfo(
                        hw_version=info.hw_version,
                        fw_version=info.fw_version,
                        serial=info.serial,
                        hw_type=info.hw_type,
                        can_num=info.can_num,
                    )
            _DEVICE_CACHE[key] = [self._dev, self.device_info, 1]
            return self.device_info

    def close_device(self) -> None:
        self.stop()
        key = (str(self.sdk_dir), self.device_type, self.device_index)
        handle = 0
        with _DEVICE_CACHE_LOCK:
            with self._lock:
                handle = self._dev
                self._dev = 0
            entry = _DEVICE_CACHE.get(key)
            if entry is not None and entry[0] == handle:
                entry[2] -= 1
                if entry[2] > 0:
                    handle = 0          # another channel still uses it
                else:
                    del _DEVICE_CACHE[key]
        if handle:
            self._sdk_call(self._z.CloseDevice, handle)

    # ------------------------------------------------------------------
    # LIN channel
    # ------------------------------------------------------------------

    def start(self, master: bool, baud: int, checksum_mode: int = protocol.STATUS_ENHANCED) -> None:
        if not self._dev:
            raise ZlgError("Device is not open")
        if not 1000 <= int(baud) <= 20000:
            raise ZlgError(f"LIN baud must be 1000..20000, got {baud}")
        checksum_mode = int(checksum_mode)
        if checksum_mode not in (protocol.STATUS_CLASSIC, protocol.STATUS_ENHANCED):
            raise ZlgError(f"Unsupported checksum mode {checksum_mode}")

        with self._lock:
            if self._chn:
                self._reset_locked()
            cfg = self._mod.ZCAN_LIN_INIT_CONFIG()
            cfg.linMode = 1 if master else 0
            cfg.chkSumMode = checksum_mode
            cfg.maxLength = 8
            cfg.linBaud = int(baud)
            chn = self._sdk_call(self._z.InitLIN, self._dev, self.channel, cfg)
            if not chn:
                raise ZlgError(
                    "ZCAN_InitLIN failed. The device may not support LIN or "
                    "the firmware may be too old."
                )
            self._chn = chn
            self._master = master
            self._baud = int(baud)
            self._checksum_mode = checksum_mode

            # Internal 1k pull-up / termination.  The master needs it to drive
            # the bus; without it the device can still *receive* but its own
            # frames never appear on the wire.
            self.resistance_ok = None
            try:
                path = f"{self.channel}/lin_initenal_resistance"
                rc = self._sdk_call(self._z.ZCAN_SetValue, self._dev, path,
                                    "1" if master else "0")
                self.resistance_ok = (rc == 1)
            except Exception:
                self.resistance_ok = False

            if not self._sdk_call(self._z.StartLIN, self._chn):
                self._chn = 0
                raise ZlgError(
                    "ZCAN_StartLIN failed. Check that the firmware supports "
                    "LIN and that VBAT/GND are supplied."
                )

    def _reset_locked(self) -> None:
        if self._chn:
            try:
                self._sdk_call(self._z.ResetLIN, self._chn)
            finally:
                self._chn = 0

    def stop(self) -> None:
        with self._lock:
            self._reset_locked()

    @property
    def is_started(self) -> bool:
        return bool(self._chn)

    # ------------------------------------------------------------------
    # Transmit
    # ------------------------------------------------------------------

    def _pid_for_tx(self, frame_id: int) -> int:
        if self.tx_pid_mode == "id":
            return frame_id & 0x3F
        return protocol.make_pid(frame_id)

    def send_header(self, frame_id: int, attempts: int = 4) -> None:
        if not self._chn:
            raise ZlgError("LIN channel is not started")
        msg = self._mod.ZCAN_LIN_MSG()
        msg.chnl = self.channel
        msg.dataType = 0
        msg.data.zcanLINData.PID = self._pid_for_tx(frame_id)
        count = 0
        for attempt in range(attempts):
            with self._lock:
                count = self._sdk_call(self._z.TransmitLIN, self._chn, msg, 1)
            if count:
                return
            # The device refuses a transmit while the bus/queue is still busy
            # (typical when the other channel or another node is driving the
            # wire).  A short retry keeps the frame instead of dropping it.
            time.sleep(0.002 * (attempt + 1))
        raise ZlgError(f"ZCAN_TransmitLIN failed for ID 0x{frame_id:02X}")

    def set_publish(self, frame_id: int, data: bytes,
                    checksum_mode: Optional[int] = None) -> None:
        if not self._chn:
            raise ZlgError("LIN channel is not started")
        data = bytes(data[:8])
        if checksum_mode not in (None, protocol.STATUS_CLASSIC, protocol.STATUS_ENHANCED, 0):
            checksum_mode = self._checksum_mode
        cfg = self._mod.ZCAN_LIN_PUBLISH_CFG()
        cfg.ID = frame_id & 0x3F
        cfg.dataLen = len(data)
        for i, b in enumerate(data):
            cfg.data[i] = b
        cfg.chkSumMode = 0 if checksum_mode is None else int(checksum_mode)
        ret = 0
        for attempt in range(4):
            with self._lock:
                ret = self._sdk_call(self._z.SetLINPublish, self._chn, cfg, 1)
            if ret:
                break
            time.sleep(0.002 * (attempt + 1))
        if not ret:
            raise ZlgError(f"ZCAN_SetLINPublish failed for ID 0x{frame_id:02X}")

    def clear_publish(self, frame_id: int) -> None:
        if not self._chn:
            raise ZlgError("LIN channel is not started")
        cfg = self._mod.ZCAN_LIN_SUBSCIBE_CFG()
        cfg.ID = frame_id & 0x3F
        cfg.dataLen = 0xFF
        cfg.chkSumMode = 3
        with self._lock:
            ret = self._sdk_call(self._z.SetLINSubscribe, self._chn, cfg, 1)
        if not ret:
            raise ZlgError(f"ZCAN_SetLINSubscribe failed for ID 0x{frame_id:02X}")

    def send_data(self, frame_id: int, data: bytes,
                  checksum_mode: Optional[int] = None) -> None:
        self.set_publish(frame_id, data, checksum_mode)
        self.send_header(frame_id)

    def wakeup(self) -> None:
        if not self._chn:
            raise ZlgError("LIN channel is not started")
        dll = getattr(self._z, "_ZCAN__dll")
        with self._lock:
            ret = self._sdk_call(dll.ZCAN_WakeUpLIN, self._chn)
        if not ret:
            raise ZlgError("ZCAN_WakeUpLIN failed")

    # ------------------------------------------------------------------
    # Receive
    # ------------------------------------------------------------------

    def receive_once(self, max_count: int = 100) -> list[LinMessage]:
        if not self._chn:
            return []
        with self._lock:
            count = self._sdk_call(self._z.GetLINReceiveNum, self._chn)
            if not count:
                return []
            count = min(int(count), max_count)
            msgs, got = self._sdk_call(self._z.ReceiveLIN, self._chn, count, 10)
        out: list[LinMessage] = []
        for i in range(int(got)):
            m = msgs[i]
            if m.dataType == 0:
                ld = m.data.zcanLINData
                rx = ld.RxData
                data_len = min(int(rx.dataLen), 8)
                data = bytes(int(rx.data[j]) for j in range(data_len))
                pid = int(ld.PID)
                frame_id = pid & 0x3F
                if frame_id in (0x3C, 0x3D):
                    status = protocol.STATUS_CLASSIC
                else:
                    status = self._checksum_mode
                out.append(LinMessage(
                    kind="data", channel=m.chnl, frame_id=frame_id, pid=pid,
                    data=data, checksum=int(rx.chkSum),
                    direction=int(rx.dir), timestamp_us=int(rx.timeStamp),
                    status=status,
                ))
            elif m.dataType == 1:
                er = m.data.zcanLINErrData
                data_len = min(int(er.dataLen), 8)
                data = bytes(int(er.Data[j]) for j in range(data_len))
                pid = int(er.PID)
                out.append(LinMessage(
                    kind="error", channel=m.chnl, frame_id=pid & 0x3F,
                    pid=pid, data=data, checksum=int(er.chkSum),
                    direction=int(er.dir), timestamp_us=int(er.timeStamp),
                    status=protocol.STATUS_ERROR,
                    err_stage=int(er.errStage), err_reason=int(er.errReason),
                ))
            elif m.dataType == 2:
                ev = m.data.zcanLINEventData
                out.append(LinMessage(
                    kind="event", channel=m.chnl, timestamp_us=int(ev.timeStamp),
                    event_type=int(ev.type), status=protocol.STATUS_HEADER,
                ))
        return out

    def start_receive_thread(self, callback: Callable[[LinMessage], None]) -> None:
        if self._rx_thread and self._rx_thread.is_alive():
            return
        self._running = True

        def run() -> None:
            while self._running:
                try:
                    messages = self.receive_once()
                except Exception as exc:  # keep the bridge alive
                    callback(LinMessage(kind="backend_error", status=protocol.STATUS_ERROR,
                                        data=str(exc).encode("utf-8", "replace")))
                    time.sleep(0.2)
                    continue
                if not messages:
                    # USB round-trip per poll: keep it gentle so the device is
                    # not starved of time for its own LIN response window.
                    time.sleep(0.005)
                    continue
                for msg in messages:
                    try:
                        callback(msg)
                    except Exception:
                        pass

        self._rx_thread = threading.Thread(target=run, name="zlg-lin-rx", daemon=True)
        self._rx_thread.start()

    def stop_receive_thread(self) -> None:
        self._running = False
        if self._rx_thread:
            self._rx_thread.join(timeout=2.0)
            self._rx_thread = None


# ---------------------------------------------------------------------------
# Channel discovery
# ---------------------------------------------------------------------------

@dataclass
class ChannelProbe:
    """Result of passively listening on one LIN channel for a short while."""

    channel: int
    frames: int = 0                 # data frames seen
    errors: int = 0                 # error frames seen
    ids: tuple = ()                 # distinct frame ids, ascending
    error: str = ""                 # channel could not be opened/started

    @property
    def activity(self) -> int:
        return self.frames + self.errors

    def summary(self) -> str:
        if self.error:
            return f"LIN{self.channel}: unavailable ({self.error})"
        ids = " ".join(f"0x{i:02X}" for i in self.ids) or "-"
        return (f"LIN{self.channel}: {self.frames} data / {self.errors} error "
                f"frames, IDs {ids}")


def probe_channels(
    sdk_dir: str | Path,
    *,
    device_type: int = 41,
    device_index: int = 0,
    baud: int = 19200,
    checksum: int = protocol.STATUS_ENHANCED,
    channels: tuple[int, ...] = (0, 1),
    dwell: float = 0.6,
    backend_factory: Optional[Callable[[int], "ZlgLinBackend"]] = None,
    log: Optional[Callable[[str, str], None]] = None,
) -> list[ChannelProbe]:
    """Listen passively on every channel and report what is on the bus.

    The device is opened once per channel, so the caller must not have the
    device open.  Listening in slave mode keeps the probe silent: it never
    transmits a header, so it cannot disturb an existing master.
    """
    factory = backend_factory or (lambda ch: ZlgLinBackend(
        sdk_dir, device_type=device_type, device_index=device_index, channel=ch))
    results: list[ChannelProbe] = []

    for channel in channels:
        probe = ChannelProbe(channel=channel)
        backend = factory(channel)
        try:
            backend.open_device()
            backend.start(master=False, baud=baud, checksum_mode=checksum)
        except Exception as exc:                      # device busy / no LIN
            probe.error = str(exc).splitlines()[0][:160]
            try:
                backend.close_device()
            except Exception:
                pass
            results.append(probe)
            if log:
                log("warn", probe.summary())
            continue

        ids: dict[int, int] = {}
        deadline = time.monotonic() + max(0.05, float(dwell))
        try:
            while time.monotonic() < deadline:
                for msg in backend.receive_once(200):
                    if msg.kind == "data":
                        probe.frames += 1
                        ids[msg.frame_id] = ids.get(msg.frame_id, 0) + 1
                    elif msg.kind == "error":
                        probe.errors += 1
                        ids[msg.frame_id] = ids.get(msg.frame_id, 0) + 1
                time.sleep(0.005)
        except Exception as exc:
            probe.error = str(exc).splitlines()[0][:160]
        finally:
            try:
                backend.stop()
            except Exception:
                pass
            try:
                backend.close_device()
            except Exception:
                pass

        probe.ids = tuple(sorted(ids))
        results.append(probe)
        if log:
            log("info", probe.summary())

    return results


def active_channels(results: list[ChannelProbe]) -> list[int]:
    """Channels that showed any traffic (data or error frames)."""
    return [probe.channel for probe in results if probe.activity > 0]


def pick_active_channel(results: list[ChannelProbe], default: int = 0) -> int:
    """Return the channel with the most traffic, or ``default`` if silent.

    Only use this for convenience.  When more than one channel carries
    traffic the result is a guess, so callers should check
    :func:`active_channels` and ask the user to choose instead.
    """
    best = max(results, key=lambda p: (p.activity, -p.channel), default=None)
    if best is None or best.activity == 0:
        return default
    return best.channel


__all__ = ["ZlgLinBackend", "ZlgError", "LinMessage", "DeviceInfo",
           "ChannelProbe", "probe_channels", "pick_active_channel",
           "active_channels"]
