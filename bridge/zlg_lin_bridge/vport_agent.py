"""Elevated helper that owns the com0com pairs of one bridge session.

Creating or deleting a virtual COM pair touches the PnP device tree, which
needs administrator rights.  Doing that on every Start/Stop would pop a UAC
prompt each time *and* still leave phantom ports behind when the GUI is killed.

So the GUI starts this agent once, through a single UAC prompt, and the agent

1. removes pairs left behind by an earlier (crashed) run,
2. installs the pairs this session needs (``COM40/41``, ``COM42/43`` ...),
3. sleeps until the GUI asks it to clean up **or** until the GUI process
   disappears - closed, crashed or killed in Task Manager,
4. removes exactly the pairs it created and exits.

Because the agent, not the GUI, performs the removal, the ports cannot outlive
the GUI: the moment the GUI process is gone the agent wakes up and deletes
them.  No second UAC prompt is involved.

The agent talks to the GUI through three small files in a temporary directory
so no extra IPC library is required:

``request.json``   written by the GUI before launching the agent
``status.json``    written by the agent (``starting`` / ``installed`` /
                   ``error`` / ``cleanup`` / ``done``)
``stop.flag``      created by the GUI to ask for an orderly cleanup
"""

from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable, Optional

from . import vport

#: How long the GUI waits for the UAC prompt plus ``setupc`` per session.
START_TIMEOUT = 180.0
#: How long the GUI waits for the agent to remove the pairs again.
STOP_TIMEOUT = 90.0

_WAIT_TIMEOUT = 0x00000102
_SYNCHRONIZE = 0x00100000


# ---------------------------------------------------------------------------
# Small helpers shared by both sides
# ---------------------------------------------------------------------------

def _write_json(path: Path, payload: dict) -> None:
    """Write ``payload`` atomically so the reader never sees half a file."""
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def _read_json(path: Path) -> Optional[dict]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _grant_current_user(path: Path) -> None:
    """Keep the agent's files readable by this (unelevated) process.

    Files written by the elevated agent inherit a DACL that only lists SYSTEM,
    Administrators and the file owner, so the GUI would get "access denied"
    when it polls ``status.json``.  An explicit ACE for the logged-in user
    fixes that without loosening anything else.
    """
    user = os.environ.get("USERNAME") or ""
    if not user:
        return
    try:
        subprocess.run(["icacls", str(path), "/grant", f"{user}:(OI)(CI)F"],
                       capture_output=True, timeout=30)
    except Exception:
        pass


def parent_alive(pid: int) -> bool:
    """True while the process ``pid`` is still running (Windows only)."""
    if pid <= 0:
        return False
    try:
        k32 = ctypes.windll.kernel32
        k32.OpenProcess.restype = ctypes.c_void_p
        k32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        k32.WaitForSingleObject.restype = ctypes.c_uint32
        k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = k32.OpenProcess(_SYNCHRONIZE, False, int(pid))
        if not handle:
            return False
        try:
            return k32.WaitForSingleObject(handle, 0) == _WAIT_TIMEOUT
        finally:
            k32.CloseHandle(handle)
    except Exception:
        return False


def _remove_pair_if_matches(index: int, ports: list[int]) -> bool:
    """Remove pair ``index`` only when it still owns ``ports``.

    The index can be recycled by com0com, so blindly removing ``#0`` after a
    restart could delete a pair somebody else just created.
    """
    try:
        current = {pair.index: pair for pair in vport.list_pairs()}
    except vport.VportError:
        return False
    pair = current.get(index)
    if pair is None or sorted(pair.ports) != sorted(ports):
        return False
    try:
        vport.remove_pair(index)
        return True
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Agent side (runs elevated)
# ---------------------------------------------------------------------------

def _gui_side(pair: vport.Pair, app_first: bool) -> tuple[str, str]:
    """Return ``(app_port, bridge_port)`` for a freshly created pair."""
    if app_first:
        return pair.a_name, pair.b_name
    return pair.b_name, pair.a_name


def _allocate_pair(base: int, used: set[int],
                   slot: int) -> tuple[int, int, bool]:
    """Pick two free consecutive COM numbers for one channel.

    The first channel prefers ``COM40/41``, the second ``COM42/43`` and so on.
    If those exact numbers are already taken by something else (a real USB
    adapter on COM40, say) the next *even-aligned* pair is used - COM42/43
    instead of COM40/41 - so the layout stays predictable.

    Returns ``(app_port, bridge_port, moved)``.
    """
    preferred = base + 2 * slot
    candidate = base
    limit = base + vport.MAX_PORT_SEARCH
    while candidate < limit:
        if candidate not in used and candidate + 1 not in used:
            return candidate, candidate + 1, candidate != preferred
        candidate += 2
    numbers = vport.pick_free_numbers(2, base, used=used)
    return numbers[0], numbers[1], True


def run_agent(request_path: Path, status_path: Path, control_path: Path) -> int:
    """Run the helper and always delete the session directory afterwards."""
    try:
        return _run_agent(request_path, status_path, control_path)
    finally:
        import shutil

        shutil.rmtree(Path(request_path).parent, ignore_errors=True)


def _purge_stale_session_dirs(own_dir: Path) -> None:
    """Delete session directories of helpers that are no longer running.

    They only survive when the GUI was killed before the helper finished; the
    helper itself removes its directory on exit.
    """
    import shutil

    try:
        siblings = [d for d in own_dir.parent.glob("zlg_lin_agent_*")
                    if d.is_dir() and d != own_dir]
    except Exception:
        return
    for directory in siblings:
        payload = _read_json(directory / "status.json") or {}
        agent_pid = int(payload.get("agent_pid") or 0)
        if agent_pid and parent_alive(agent_pid):
            continue                      # another session is still alive
        shutil.rmtree(directory, ignore_errors=True)


def _run_agent(request_path: Path, status_path: Path, control_path: Path) -> int:
    request = _read_json(request_path) or {}
    created: list[dict] = []
    _purge_stale_session_dirs(Path(request_path).parent)

    def report(phase: str, **extra) -> None:
        payload = {"phase": phase, "agent_pid": os.getpid(), "pairs": list(created)}
        payload.update(extra)
        try:
            _write_json(status_path, payload)
        except Exception:
            pass

    report("starting")
    notes: list[str] = []
    try:
        base = int(request.get("base", vport.DEFAULT_PORT_BASE))
        count = int(request.get("count", 1))
        app_first = bool(request.get("app_first", True))

        if request.get("cleanup_stale", True):
            released: set[int] = set()
            for stale in vport.list_pairs():
                if stale.is_enabled and min(stale.ports) >= base:
                    released |= set(stale.ports)
                    notes.append(f"removed leftover pair {stale}")
                    try:
                        vport.remove_pair(stale.index)
                    except Exception:
                        pass
            if released:
                vport.wait_for_release(released, timeout=6.0)

        # Deterministic numbering so LIN0 always gets COM40/41 and LIN1 gets
        # COM42/43; if those numbers are taken the next free pair is used.
        used = vport.used_port_numbers()
        for slot in range(count):
            app_port, bridge_port, moved = _allocate_pair(base, used, slot)
            if moved:
                notes.append(
                    f"COM{base + 2 * slot}/COM{base + 2 * slot + 1} is already "
                    f"in use, using COM{app_port}/COM{bridge_port} instead"
                )
            pair = vport.install_pair(app_port, bridge_port)
            used |= {app_port, bridge_port}
            app_name, bridge_name = _gui_side(pair, app_first)
            created.append({"index": pair.index, "ports": sorted(pair.ports),
                            "app_port": app_name, "bridge_port": bridge_name,
                            "slot": slot})
            report("starting", notes=notes)   # progress, one pair at a time

        report("installed", notes=notes)
    except Exception as exc:
        report("error", error=str(exc), notes=notes)
        _cleanup(created)
        report("done", error=str(exc), notes=notes)
        return 1

    # ---- stay alive until the GUI is gone or asks for an orderly stop ----
    parent_pid = int(request.get("parent_pid", 0))
    while True:
        if control_path.exists():
            break
        if not parent_alive(parent_pid):
            break
        time.sleep(0.25)

    report("cleanup", notes=notes)
    _cleanup(created)
    report("done", notes=notes)
    return 0


def _cleanup(created: list[dict]) -> None:
    """Remove every pair we created (matched by index *and* port numbers)."""
    for entry in list(created):
        _remove_pair_if_matches(int(entry["index"]), list(entry.get("ports", [])))
    created.clear()


# ---------------------------------------------------------------------------
# GUI side
# ---------------------------------------------------------------------------

def _ps_quote(text: str) -> str:
    return "'" + str(text).replace("'", "''") + "'"


class AgentSession:
    """Client handle for one agent process.

    ``start()`` blocks until the pairs exist, ``stop()`` asks for an orderly
    cleanup.  If the GUI dies without calling ``stop()`` the agent notices the
    dead parent and cleans up by itself.
    """

    def __init__(self, base: int = vport.DEFAULT_PORT_BASE, count: int = 1,
                 app_first: bool = True, cleanup_stale: bool = True) -> None:
        self.base = base
        self.count = count
        self.app_first = app_first
        self.cleanup_stale = cleanup_stale
        self.dir = Path(tempfile.mkdtemp(prefix="zlg_lin_agent_"))
        self.request_path = self.dir / "request.json"
        self.status_path = self.dir / "status.json"
        self.control_path = self.dir / "stop.flag"
        self.pairs: list[vport.Pair] = []
        self.agent_pid = 0
        self._stopped = False

    # -- lifecycle -----------------------------------------------------

    def start(self, log: Optional[Callable[[str, str], None]] = None) -> list[vport.Pair]:
        if not vport.is_installed():
            raise vport.VportError(
                "com0com is not installed, so no virtual COM pair can be created.\n"
                "Install com0com-3.0.0.0-i386-and-x64-signed.zip first."
            )
        _write_json(self.request_path, {
            "parent_pid": os.getpid(),
            "base": self.base,
            "count": self.count,
            "app_first": self.app_first,
            "cleanup_stale": self.cleanup_stale,
        })
        _grant_current_user(self.dir)
        self._launch(log)
        try:
            payload = self._wait_for({"installed", "error", "done"}, START_TIMEOUT, log)
        except vport.VportError:
            # The helper may be alive but its status file unreadable; if the
            # pairs are there we can still continue.
            fallback = self._adopt_expected_pairs()
            if fallback:
                if log:
                    log("warn", "com0com helper did not report back; using the "
                                "pairs it created anyway.")
                self.pairs = fallback
                return self.pairs
            raise
        if payload.get("phase") != "installed":
            raise vport.VportError(
                payload.get("error")
                or "The com0com helper did not create the virtual pair."
            )
        self.agent_pid = int(payload.get("agent_pid") or 0)
        self.pairs = [self._to_pair(entry) for entry in payload.get("pairs", [])]
        if log:
            for note in payload.get("notes", []):
                log("warn", note)
        for pair, entry in zip(self.pairs, payload.get("pairs", [])):
            if log:
                log("info", f"Agent created pair {pair} "
                            f"(app {entry.get('app_port')}, "
                            f"bridge {entry.get('bridge_port')})")
        return self.pairs

    def stop(self, log: Optional[Callable[[str, str], None]] = None) -> None:
        """Ask the agent to delete the pairs and wait until they are gone."""
        if self._stopped:
            return
        self._stopped = True
        try:
            self.control_path.write_text("stop\n", encoding="utf-8")
        except Exception:
            pass
        targets = {tuple(sorted(pair.ports)) for pair in self.pairs}
        deadline = time.time() + STOP_TIMEOUT
        while time.time() < deadline:
            if not self._pairs_present(targets):
                if log:
                    log("info", "Virtual pair(s) removed")
                self._cleanup_dir()
                return
            time.sleep(0.2)
        if log:
            log("warn", "The com0com helper did not remove the virtual pair(s) "
                        "in time")
        self._cleanup_dir()

    @staticmethod
    def _pairs_present(targets: set[tuple[int, ...]]) -> bool:
        if not targets:
            return False
        try:
            live = {tuple(sorted(pair.ports))
                    for pair in vport.list_pairs() if pair.is_enabled}
        except vport.VportError:
            return True                     # cannot tell - keep waiting
        return bool(targets & live)

    def kill(self) -> None:
        """Terminate the agent (used when the orderly path failed)."""
        if self.agent_pid:
            try:
                subprocess.run(
                    ["taskkill", "/PID", str(self.agent_pid), "/F"],
                    capture_output=True, timeout=15,
                )
            except Exception:
                pass
        self._cleanup_dir()

    # -- internals -----------------------------------------------------

    @staticmethod
    def _to_pair(entry: dict) -> vport.Pair:
        ports = sorted(int(p) for p in entry.get("ports", []))
        return vport.Pair(index=int(entry["index"]),
                          a_port=ports[0] if ports else None,
                          b_port=ports[1] if len(ports) > 1 else None)

    def _adopt_expected_pairs(self) -> list[vport.Pair]:
        """Last resort: accept pairs sitting on our usual numbers."""
        wanted = []
        for slot in range(self.count):
            wanted.append((self.base + 2 * slot, self.base + 2 * slot + 1))
        try:
            live = [pair for pair in vport.list_pairs() if pair.is_enabled]
        except vport.VportError:
            return []
        found: list[vport.Pair] = []
        for app_port, bridge_port in wanted:
            for pair in live:
                if sorted(pair.ports) == [app_port, bridge_port]:
                    found.append(pair)
                    break
        return found if len(found) == self.count else []

    def _launch(self, log: Optional[Callable[[str, str], None]]) -> None:
        exe = Path(sys.executable)
        pythonw = exe.with_name("pythonw.exe")
        if pythonw.exists():
            exe = pythonw
        module_dir = Path(__file__).resolve().parents[1]
        args = [
            "-m", "zlg_lin_bridge.vport_agent",
            "--request", str(self.request_path),
            "--status", str(self.status_path),
            "--control", str(self.control_path),
        ]
        arg_list = ",".join(_ps_quote(a) for a in args)
        command = (
            f"Start-Process -FilePath {_ps_quote(str(exe))} "
            f"-WorkingDirectory {_ps_quote(str(module_dir))} "
            f"-WindowStyle Hidden -Verb RunAs -ArgumentList {arg_list}"
        )
        if log:
            log("info", "Starting the elevated com0com helper (UAC prompt)...")
        try:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                 "-Command", command],
                capture_output=True, text=True, timeout=120,
            )
        except subprocess.TimeoutExpired:
            raise vport.VportError(
                "The UAC prompt for the com0com helper timed out."
            ) from None
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip()
            raise vport.VportError(
                "Could not start the com0com helper.\n"
                "The UAC prompt was probably declined.\n"
                + detail
            )

    def _wait_for(self, wanted: set[str], timeout: float,
                  log: Optional[Callable[[str, str], None]] = None) -> dict:
        deadline = time.time() + timeout
        last_phase = ""
        while time.time() < deadline:
            payload = _read_json(self.status_path)
            if payload:
                phase = str(payload.get("phase", ""))
                if phase != last_phase:
                    last_phase = phase
                    if log and phase in ("starting", "installed", "cleanup", "done"):
                        log("info", f"com0com helper: {phase}")
                if phase in wanted:
                    return payload
            time.sleep(0.2)
        raise vport.VportError(
            "The com0com helper stopped responding "
            f"(last status: {last_phase or 'none'})."
        )

    def _cleanup_dir(self) -> None:
        for path in (self.request_path, self.status_path, self.control_path):
            try:
                path.unlink(missing_ok=True)
            except Exception:
                pass
        try:
            self.dir.rmdir()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Entry point for the elevated process
# ---------------------------------------------------------------------------

def main(argv: Optional[list[str]] = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="com0com helper for the LIN bridge")
    parser.add_argument("--request", required=True)
    parser.add_argument("--status", required=True)
    parser.add_argument("--control", required=True)
    args = parser.parse_args(argv)
    return run_agent(Path(args.request), Path(args.status), Path(args.control))


if __name__ == "__main__":
    sys.exit(main())
