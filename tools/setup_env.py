"""One-click environment check / setup for the LIN bridge package.

Run from the project root:

    setup_env.bat
    python tools/setup_env.py
    python tools/setup_env.py --check      # report only, non-interactive

What it checks
  1. Python version and bitness (needs 3.10+ 64-bit)
  2. pyserial                                -> can install
  3. com0com signed driver                   -> can install (bundled)
  4. ZLG SDK (zlgcan.py / zlgcan.dll)        -> can copy from a path you give
  5. USBCANFD-200U on USB                    -> report only (driver is vendor)
  6. CAN_LIN_Tool V6.0 runtime files         -> can re-copy (bundled)

Everything it installs stays on this machine; nothing is sent anywhere.
"""

from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

ROOT = Path(__file__).resolve().parents[1]
BRIDGE = ROOT / "bridge"
VENDOR = ROOT / "vendor"
TOOL_DIR = VENDOR / "CAN_LIN_Tool_V6.0"
COM0COM_DIR = VENDOR / "com0com"

SDK_CANDIDATES = (
    ROOT / "docs" / "python",
    ROOT / "vendor" / "zlg_sdk",
    BRIDGE / "docs" / "python",
)

#: Files the tool cannot start without (verified by launching the trimmed copy).
TOOL_FILES = (
    "CAN_LIN_Tool_V6.0.exe",
    "Qt5Core.dll", "Qt5Gui.dll", "Qt5Widgets.dll", "Qt5SerialPort.dll",
    "Qt5Svg.dll", "libgcc_s_dw2-1.dll", "libstdc++-6.dll",
    "libwinpthread-1.dll", "qt.conf",
    "platforms/qwindows.dll", "styles/qwindowsvistastyle.dll",
    "imageformats/qico.dll", "iconengines/qsvgicon.dll",
)

COM0COM_HINTS = ("com0com", "setup_com0com")

OK = "[ OK ]"
BAD = "[MISS]"
WARN = "[WARN]"


@dataclass
class Check:
    name: str
    ok: bool
    detail: str
    fix: Optional[Callable[[], bool]] = None
    optional: bool = False


# ---------------------------------------------------------------------------
# Individual checks
# ---------------------------------------------------------------------------

def check_python() -> Check:
    version = ".".join(str(v) for v in sys.version_info[:3])
    bits = 64 if sys.maxsize > 2 ** 32 else 32
    ok = sys.version_info >= (3, 10) and bits == 64
    detail = f"Python {version} ({bits}-bit)"
    if not ok:
        detail += " - need 3.10+ 64-bit"
    return Check("Python", ok, detail)


def check_pyserial() -> Check:
    try:
        import serial  # noqa: F401
        import serial.tools.list_ports  # noqa: F401
    except Exception as exc:
        return Check("pyserial", False, f"not installed ({exc})", install_pyserial)
    return Check("pyserial", True, getattr(serial, "__version__", "installed"))


def install_pyserial() -> bool:
    commands = [
        [sys.executable, "-m", "pip", "install", "--upgrade", "pyserial"],
        [sys.executable, "-m", "pip", "install", "--upgrade", "pyserial",
         "-i", "https://pypi.tuna.tsinghua.edu.cn/simple"],
    ]
    for cmd in commands:
        print(f"  $ {' '.join(cmd[2:])}")
        if subprocess.run(cmd).returncode == 0:
            return True
        print("  retrying with a mirror...")
    return False


def com0com_setupc() -> Optional[Path]:
    for base in (Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")),
                 Path(os.environ.get("ProgramFiles", r"C:\Program Files"))):
        exe = base / "com0com" / "setupc.exe"
        if exe.exists():
            return exe
    return None


def check_com0com() -> Check:
    exe = com0com_setupc()
    if exe:
        return Check("com0com", True, str(exe.parent))
    return Check("com0com", False, "not installed", install_com0com)


def install_com0com() -> bool:
    installers = sorted(COM0COM_DIR.glob("*x64*.exe")) or sorted(COM0COM_DIR.glob("*.exe"))
    if not installers:
        print(f"  no installer found in {COM0COM_DIR}")
        print("  put Setup_com0com_v3.0.0.0_W7_x64_signed.exe there and retry")
        return False
    installer = installers[0]
    print(f"  launching {installer.name} (accept the UAC prompt)")
    try:
        rc = ctypes.windll.shell32.ShellExecuteW(
            None, "runas", str(installer), "", str(installer.parent), 1)
    except Exception as exc:
        print(f"  launch failed: {exc}")
        return False
    if rc <= 32:
        print("  launch was refused (UAC declined?)")
        return False
    print("  follow the installer, then run this check again")
    return True


def sdk_dir() -> Optional[Path]:
    for candidate in SDK_CANDIDATES:
        if (candidate / "zlgcan.py").exists() and (candidate / "zlgcan.dll").exists():
            return candidate
    return None


def check_sdk() -> Check:
    found = sdk_dir()
    if found:
        return Check("ZLG SDK", True, str(found))
    return Check("ZLG SDK", False,
                 "zlgcan.py / zlgcan.dll not found", install_sdk)


def install_sdk() -> bool:
    print("  the ZLG SDK is a vendor folder with zlgcan.py, zlgcan.dll and kerneldlls\\")
    print("  it usually sits next to the ZLG demo code, e.g. ...\\python\\")
    raw = input("  paste the SDK folder path (or leave empty to skip): ").strip().strip('"')
    if not raw:
        return False
    source = Path(raw)
    if not (source / "zlgcan.py").exists():
        print(f"  {source} does not contain zlgcan.py")
        return False
    target = ROOT / "docs" / "python"
    print(f"  copying {source} -> {target} (about 32 MB, please wait)")
    try:
        shutil.copytree(source, target, dirs_exist_ok=True)
    except Exception as exc:
        print(f"  copy failed: {exc}")
        return False
    return True


def check_usb_device() -> Check:
    script = (
        "$d = Get-PnpDevice -PresentOnly -ErrorAction SilentlyContinue | "
        "Where-Object { $_.InstanceId -like 'USB*VID_3068*' -or "
        "$_.FriendlyName -like '*USBCANFD*' }; "
        "if ($d) { $d | ForEach-Object { $_.FriendlyName }; } else { 'none' }"
    )
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command", script],
            capture_output=True, text=True, timeout=30).stdout.strip()
    except Exception as exc:
        return Check("USBCANFD-200U", False, f"query failed: {exc}", optional=True)
    if out and "none" not in out.lower():
        return Check("USBCANFD-200U", True, out.splitlines()[0].strip(), optional=True)
    return Check("USBCANFD-200U", False,
                 "not detected - plug it in and install the ZLG USB driver",
                 optional=True)


def check_tool_runtime() -> Check:
    missing = [name for name in TOOL_FILES if not (TOOL_DIR / name).exists()]
    if not missing:
        size = sum(p.stat().st_size for p in TOOL_DIR.rglob("*") if p.is_file())
        return Check("CAN_LIN_Tool V6.0", True,
                     f"{TOOL_DIR.name} ({size / 1024 / 1024:.0f} MB)", install_tool_files)
    return Check("CAN_LIN_Tool V6.0", False,
                 f"missing {len(missing)} file(s): {', '.join(missing[:3])}...",
                 install_tool_files)


def install_tool_files() -> bool:
    print("  the runtime is expected in:")
    print(f"    {TOOL_DIR}")
    print("  copy the whole folder from the vendor package "
          "(01_CAN_LIN_Tool V6.0上位机\\can_lin_tool_v6.0):")
    print("    CAN_LIN_Tool_V6.0.exe + Qt5*.dll + libgcc/libstdc++/libwinpthread")
    print("    qt.conf + platforms\\qwindows.dll")
    raw = input("  paste the source folder path (or leave empty to skip): ").strip().strip('"')
    if not raw:
        return False
    source = Path(raw)
    if not (source / "CAN_LIN_Tool_V6.0.exe").exists():
        print("  that folder does not contain CAN_LIN_Tool_V6.0.exe")
        return False
    try:
        TOOL_DIR.mkdir(parents=True, exist_ok=True)
        for name in TOOL_FILES:
            src = source / name
            if not src.exists():
                print(f"  warning: {name} missing in the source")
                continue
            dst = TOOL_DIR / name
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
    except Exception as exc:
        print(f"  copy failed: {exc}")
        return False
    return True


CHECKS = (
    check_python, check_pyserial, check_com0com, check_sdk,
    check_usb_device, check_tool_runtime,
)


# ---------------------------------------------------------------------------
# Menu
# ---------------------------------------------------------------------------

def run_checks() -> list[Check]:
    results = []
    for number, func in enumerate(CHECKS, 1):
        print(f"[{number}/{len(CHECKS)}] {func.__name__[6:].replace('_', ' ')} ...",
              end=" ", flush=True)
        try:
            check = func()
        except Exception as exc:
            check = Check(func.__name__, False, f"check failed: {exc}")
        mark = OK if check.ok else (WARN if check.optional else BAD)
        results.append(check)
        print(f"{mark} {check.detail}", flush=True)
    return results


def print_summary(results: list[Check]) -> int:
    broken = [c for c in results if not c.ok and not c.optional]
    warned = [c for c in results if not c.ok and c.optional]
    print()
    if not broken:
        print("环境检查通过，可以运行：")
        print(f"  {ROOT / 'setup_env.bat'}  ->  [4] 启动桥接界面")
        if warned:
            print("提示（不影响桥接运行）：")
            for c in warned:
                print(f"  - {c.name}: {c.detail}")
        return 0
    print("还缺这些必需项：")
    for c in broken:
        print(f"  - {c.name}: {c.detail}")
        if c.fix:
            print(f"      菜单 [2] 可以尝试自动安装")
    return 1


def install_missing(results: list[Check]) -> None:
    missing = [c for c in results if not c.ok and c.fix]
    if not missing:
        print("没有需要自动安装的项目。")
        return
    print(f"将尝试处理 {len(missing)} 项：")
    for check in missing:
        print()
        print(f"== {check.name} ==")
        try:
            done = bool(check.fix())
        except Exception as exc:
            print(f"  失败：{exc}")
            done = False
        print("  完成" if done else "  未完成")


def open_target(path: Path, label: str) -> None:
    if not path.exists():
        print(f"找不到 {path}")
        return
    print(f"启动 {label}: {path}")
    try:
        if path.suffix.lower() in (".exe", ".bat"):
            subprocess.Popen([str(path)], cwd=str(path.parent))
        else:
            os.startfile(str(path))     # noqa: S606 - Windows only
    except Exception as exc:
        print(f"启动失败：{exc}")


def launch_bridge() -> None:
    python = ROOT / "vendor" / "python" / "python.exe"
    exe = python if python.exists() else Path(sys.executable)
    env = dict(os.environ)
    env["PYTHONPATH"] = str(BRIDGE) + os.pathsep + env.get("PYTHONPATH", "")
    try:
        subprocess.Popen([str(exe), "-m", "zlg_lin_bridge.gui"], cwd=str(BRIDGE), env=env)
        print("桥接界面已启动（首次启动会弹一次 UAC 创建虚拟串口）")
    except Exception as exc:
        print(f"启动失败：{exc}")


MENU = """
============================================================
  ZLG USBCANFD-200U <-> CAN_LIN_Tool V6.0  LIN 桥接  环境配置
============================================================
  1  检测环境
  2  一键安装 / 修复缺失项
  3  打开 CAN_LIN_Tool V6.0
  4  启动桥接界面
  0  退出
"""


def interactive() -> int:
    while True:
        print(MENU)
        choice = input("请选择: ").strip()
        if choice == "1":
            results = run_checks()
            print_summary(results)
        elif choice == "2":
            install_missing(run_checks())
        elif choice == "3":
            open_target(TOOL_DIR / "CAN_LIN_Tool_V6.0.exe", "CAN_LIN_Tool")
        elif choice == "4":
            launch_bridge()
        elif choice in ("0", "q", ""):
            return 0
        else:
            print("无效选择")


def main(argv: Optional[list[str]] = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    print(f"项目目录: {ROOT}")
    if "--check" in argv:
        return print_summary(run_checks())
    return interactive()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\n已取消")
        sys.exit(1)
