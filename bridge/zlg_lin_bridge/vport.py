"""Virtual COM pair management on top of com0com.

``CAN_LIN_Tool V6.0`` only enumerates real Windows serial ports (it is a Qt
application using ``QSerialPortInfo``), so the only way to feed it LIN traffic
is a null-modem pair.  com0com is the standard free implementation.

Creating or removing a pair changes the PnP device tree, which needs
administrator rights.  This module therefore shells out to ``setupc.exe`` and
re-launches it through UAC when the current process is not elevated.  Callers
only see "the pair exists now" / "the pair is gone"; the single UAC prompt is
the price of not leaving phantom COM ports behind.

The helpers are plain functions on purpose: everything except the ``setupc``
invocation can be unit tested without a driver.
"""

from __future__ import annotations

import ctypes
import os
import re
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional

#: Candidate installation directories (x86 is where the signed installer puts it).
COM0COM_DIRS = (
    Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "com0com",
    Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "com0com",
)

#: Port numbers below this are usually taken by real adapters (CP210x, CH340...).
DEFAULT_PORT_BASE = 40
#: Stop searching after this many candidates, so a broken machine fails loudly.
MAX_PORT_SEARCH = 200

_PORT_RE = re.compile(r"^COM(\d+)$", re.IGNORECASE)
_PAIR_RE = re.compile(r"^CNC([AB])(\d+)$", re.IGNORECASE)

# com0com stores the chosen port name in the device node, readable without admin.
_ENUM_KEY = r"SYSTEM\CurrentControlSet\Enum\COM0COM\PORT"
_SERIALCOMM_KEY = r"HARDWARE\DEVICEMAP\SERIALCOMM"


class VportError(RuntimeError):
    pass


@dataclass(frozen=True)
class Pair:
    """One com0com bus with its two ends."""

    index: int
    a_port: Optional[int] = None
    b_port: Optional[int] = None

    @property
    def is_enabled(self) -> bool:
        return self.a_port is not None and self.b_port is not None

    @property
    def a_name(self) -> str:
        return f"COM{self.a_port}" if self.a_port is not None else ""

    @property
    def b_name(self) -> str:
        return f"COM{self.b_port}" if self.b_port is not None else ""

    @property
    def ports(self) -> list[int]:
        return [p for p in (self.a_port, self.b_port) if p is not None]

    def __str__(self) -> str:
        return f"#{self.index} {self.a_name or '-'} <-> {self.b_name or '-'}"


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------

def setupc_path() -> Optional[Path]:
    """Return ``setupc.exe`` if com0com is installed."""
    for directory in COM0COM_DIRS:
        exe = directory / "setupc.exe"
        if exe.exists():
            return exe
    return None


def is_installed() -> bool:
    return setupc_path() is not None


def parse_list(text: str) -> list[Pair]:
    """Parse ``setupc list`` output.

    The real output looks like::

                CNCA0 PortName=COM20
                CNCB0 PortName=COM21

                CNCA1 PortName=COM30
                CNCB1 PortName=COM31

    Pairs with an empty ``PortName`` (disabled) keep ``None`` for that side.
    """
    pairs: dict[int, dict[str, Optional[int]]] = {}
    for line in text.splitlines():
        tokens = line.split()
        if not tokens:
            continue
        match = _PAIR_RE.match(tokens[0])
        if not match:
            continue
        side, index = match.group(1).upper(), int(match.group(2))
        port: Optional[int] = None
        for token in tokens[1:]:
            if "=" not in token:
                continue
            key, _, value = token.partition("=")
            if key.lower() != "portname":
                continue
            port_match = _PORT_RE.match(value.strip())
            if port_match:
                port = int(port_match.group(1))
        pairs.setdefault(index, {})[side] = port
    return [
        Pair(index=index, a_port=values.get("A"), b_port=values.get("B"))
        for index, values in sorted(pairs.items())
    ]


def list_pairs() -> list[Pair]:
    """Query com0com for its pairs.

    The device nodes live in the registry and are world-readable, so no UAC
    prompt is needed just to look at the current state.  ``setupc list`` is
    only used as a fallback (it needs administrator rights).
    """
    pairs = _registry_pairs()
    if pairs is not None:
        return pairs
    if not is_installed():
        return []
    rc, output = _run_setupc(["list"])
    if rc != 0 and not output.strip():
        raise VportError(_explain_failure(output, "list"))
    return parse_list(output)


def _registry_pairs() -> Optional[list[Pair]]:
    """Read the com0com pair table from the registry (no privileges needed)."""
    try:
        import winreg
    except ImportError:  # not on Windows
        return None
    values: dict[int, dict[str, Optional[int]]] = {}
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _ENUM_KEY) as root:
            index = 0
            while True:
                try:
                    name = winreg.EnumKey(root, index)
                except OSError:
                    break
                index += 1
                match = _PAIR_RE.match(name)
                if not match:
                    continue
                side, pair_index = match.group(1).upper(), int(match.group(2))
                port: Optional[int] = None
                try:
                    with winreg.OpenKey(root, name + r"\Device Parameters") as params:
                        value, _ = winreg.QueryValueEx(params, "PortName")
                        port_match = _PORT_RE.match(str(value).strip())
                        if port_match:
                            port = int(port_match.group(1))
                except OSError:
                    pass
                values.setdefault(pair_index, {})[side] = port
    except OSError:
        return None
    return [
        Pair(index=i, a_port=v.get("A"), b_port=v.get("B"))
        for i, v in sorted(values.items())
    ]


def com0com_ports() -> list[int]:
    """Port numbers currently owned by com0com."""
    try:
        return sorted({p for pair in list_pairs() for p in pair.ports})
    except VportError:
        return []


def _registry_ports() -> list[int]:
    """Every COM port Windows knows about (registry ``SERIALCOMM``).

    pyserial's SetupAPI enumeration skips com0com ports because they use a
    custom device class, so the registry is the authoritative source here.
    """
    numbers: set[int] = set()
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _SERIALCOMM_KEY) as key:
            index = 0
            while True:
                try:
                    _, value, _ = winreg.EnumValue(key, index)
                except OSError:
                    break
                index += 1
                match = _PORT_RE.match(str(value).strip())
                if match:
                    numbers.add(int(match.group(1)))
    except Exception:
        pass
    return sorted(numbers)


def system_ports() -> list[int]:
    """Port numbers reported by the serial enumeration (real + virtual)."""
    numbers: set[int] = set(_registry_ports())
    try:
        from serial.tools import list_ports

        for info in list_ports.comports():
            match = _PORT_RE.match(info.device or "")
            if match:
                numbers.add(int(match.group(1)))
    except Exception:
        pass
    return sorted(numbers)


def used_port_numbers() -> set[int]:
    """Every COM number that is taken right now, by anything."""
    return set(system_ports()) | set(com0com_ports())


def wait_for_release(numbers: Iterable[int], timeout: float = 5.0) -> bool:
    """Wait until Windows stops advertising the given COM numbers.

    Right after a pair is removed the ``SERIALCOMM`` registry value can still
    list its ports for a moment, which would make :func:`pick_free_numbers`
    skip numbers that are actually free again.
    """
    wanted = set(numbers)
    if not wanted:
        return True
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not (wanted & set(system_ports())):
            return True
        time.sleep(0.2)
    return False


def pick_free_numbers(count: int = 2, base: int = DEFAULT_PORT_BASE,
                      used: Optional[Iterable[int]] = None) -> list[int]:
    """Return ``count`` consecutive free COM numbers starting at ``base``."""
    taken = set(used) if used is not None else used_port_numbers()
    found: list[int] = []
    candidate = max(int(base), 1)
    limit = candidate + MAX_PORT_SEARCH
    while candidate < limit and len(found) < count:
        if candidate in taken:
            found.clear()
        else:
            found.append(candidate)
        candidate += 1
    if len(found) < count:
        raise VportError(
            f"No free COM{base}..COM{base + MAX_PORT_SEARCH} range found; "
            "release some virtual ports first."
        )
    return found


# ---------------------------------------------------------------------------
# Create / remove
# ---------------------------------------------------------------------------

def ensure_pairs(count: int = 1, app_first: bool = True,
                 base: int = DEFAULT_PORT_BASE,
                 reuse: bool = True) -> list[tuple[Pair, str, bool]]:
    """Make sure ``count`` usable pairs exist.

    Returns ``[(pair, bridge_port, created), ...]``.  Existing pairs inside our
    own allocation range (``min(ports) >= base``) are adopted before new ones
    are created, so restarting the bridge does not pile up COM ports.
    """
    if count < 1:
        raise ValueError("count must be >= 1")
    if not is_installed():
        raise VportError(
            "com0com is not installed.\n"
            "Install the signed package "
            "(com0com-3.0.0.0-i386-and-x64-signed.zip) first."
        )

    results: list[tuple[Pair, str, bool]] = []
    if reuse:
        for pair in list_pairs():
            if len(results) >= count:
                break
            # Only adopt pairs that live in our own allocation range, so a
            # pair somebody created for another tool is left alone.
            if pair.is_enabled and min(pair.ports) >= base:
                app_port, bridge_port = (pair.a_name, pair.b_name) if app_first \
                    else (pair.b_name, pair.a_name)
                results.append((pair, bridge_port, False))

    while len(results) < count:
        numbers = pick_free_numbers(2, base)
        app_port, bridge_port = numbers if app_first else list(reversed(numbers))

        pair = install_pair(app_port, bridge_port)
        results.append((pair, f"COM{bridge_port}", True))

    return results


def install_pair(app_port: int, bridge_port: int) -> Pair:
    """Create one com0com pair with the given COM numbers.

    Needs administrator rights, so when the caller is not elevated this pops
    one UAC prompt.  The GUI does not use it directly: it hands the work to the
    elevated agent in :mod:`zlg_lin_bridge.vport_agent` so that only one prompt
    appears per session.
    """
    if not is_installed():
        raise VportError("com0com is not installed.")
    before = {pair.index for pair in list_pairs()}
    _run_setupc(["--silent", "install",
                 f"PortName=COM{app_port}", f"PortName=COM{bridge_port}"])
    return _wait_for_new_pair(before, app_port, bridge_port)


def ensure_pair(app_first: bool = True, base: int = DEFAULT_PORT_BASE,
                reuse: bool = True) -> tuple[Pair, str, bool]:
    """Make sure one usable pair exists (see :func:`ensure_pairs`)."""
    return ensure_pairs(1, app_first=app_first, base=base, reuse=reuse)[0]


def _wait_for_new_pair(before: set[int], app_port: int, bridge_port: int,
                       timeout: float = 8.0) -> Pair:
    deadline = time.time() + timeout
    last_error = ""
    while time.time() < deadline:
        try:
            for pair in list_pairs():
                if pair.index not in before and pair.ports == [app_port, bridge_port]:
                    _wait_for_ports_visible([app_port, bridge_port])
                    return pair
        except VportError as exc:
            last_error = str(exc)
        time.sleep(0.25)

    # Fall back to the pair that carries our numbers, even if the index was reused.
    try:
        for pair in list_pairs():
            if pair.ports == [app_port, bridge_port]:
                _wait_for_ports_visible([app_port, bridge_port])
                return pair
    except VportError as exc:
        last_error = str(exc)
    raise VportError(
        "com0com did not create the pair "
        f"(COM{app_port} <-> COM{bridge_port})."
        + (f"\n{last_error}" if last_error else "")
        + "\nCheck Device Manager for the com0com bus, or create the pair "
          "manually with com0com's Setup."
    )


def _wait_for_ports_visible(numbers: Iterable[int], timeout: float = 5.0) -> None:
    """Give Windows a moment to register the new ports in SERIALCOMM."""
    wanted = set(numbers)
    deadline = time.time() + timeout
    while time.time() < deadline:
        if wanted <= set(system_ports()):
            return
        time.sleep(0.2)


def remove_pair(index: int) -> None:
    """Delete a com0com pair (one UAC prompt when not elevated)."""
    if not is_installed():
        raise VportError("com0com is not installed.")
    _run_setupc(["--silent", "remove", str(int(index))])
    deadline = time.time() + 8.0
    while time.time() < deadline:
        if all(pair.index != index for pair in list_pairs()):
            return
        time.sleep(0.25)
    raise VportError(f"com0com refused to remove pair #{index}.")


def remove_ports(*port_numbers: int) -> None:
    """Delete the pair(s) that own the given port numbers."""
    wanted = set(port_numbers)
    for pair in list_pairs():
        if wanted & set(pair.ports):
            remove_pair(pair.index)


# ---------------------------------------------------------------------------
# setupc plumbing
# ---------------------------------------------------------------------------

def _is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _run_setupc(args: list[str], timeout: float = 90.0) -> tuple[int, str]:
    exe = setupc_path()
    if exe is None:
        raise VportError("com0com is not installed.")

    workdir = exe.parent
    log = Path(tempfile.gettempdir()) / "zlg_lin_bridge_setupc.log"
    log.unlink(missing_ok=True)

    quoted = " ".join(f"'{a}'" for a in args)
    inner = f"Set-Location -LiteralPath '{workdir}'; & '.\\setupc.exe' {quoted} *> '{log}'"
    script = Path(tempfile.gettempdir()) / "zlg_lin_bridge_setupc.ps1"
    script.write_text(inner, encoding="utf-8")

    if _is_admin():
        cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        rc = proc.returncode
        if proc.returncode != 0 and not log.exists():
            log.write_text((proc.stdout or "") + (proc.stderr or ""), encoding="utf-8")
    else:
        # One UAC prompt; the elevated shell writes its own log file.
        cmd = [
            "powershell", "-NoProfile", "-Command",
            "Start-Process -FilePath powershell -Verb RunAs -Wait -WindowStyle Hidden "
            f"-ArgumentList '-NoProfile','-ExecutionPolicy','Bypass','-File','{script}'",
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        rc = 0 if proc.returncode == 0 else proc.returncode

    output = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
    log.unlink(missing_ok=True)
    return rc, output


def _explain_failure(output: str, action: str) -> str:
    if not output.strip():
        return (f"com0com setupc {action} failed (no output). "
                "It usually means the UAC prompt was declined.")
    if "0xE000022F" in output or "digital signature" in output.lower():
        return ("com0com driver is the unsigned build and Windows rejected it "
                "(0xE000022F). Install com0com-3.0.0.0-i386-and-x64-signed.zip.")
    return f"com0com setupc {action} failed:\n{output.strip()}"


__all__ = [
    "Pair", "VportError", "DEFAULT_PORT_BASE",
    "setupc_path", "is_installed", "parse_list", "list_pairs",
    "com0com_ports", "system_ports", "used_port_numbers", "pick_free_numbers",
    "wait_for_release",
    "ensure_pair", "ensure_pairs", "install_pair", "remove_pair", "remove_ports",
]
