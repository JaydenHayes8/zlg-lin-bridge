"""Tkinter control panel for the LIN bridge.

Run from the ``bridge`` directory:

    python -m zlg_lin_bridge.gui

The application side (CAN_LIN_Tool V6.0) must open the port shown as
**App side port** - the other end of a com0com pair created here.

One process can drive LIN0 and LIN1 at the same time (two virtual ports,
two bridges).  A second GUI cannot start a bridge because the USBCANFD-200U
can only be opened by one process; a named mutex tells the user that right
away instead of failing with "device not found".

The interface is available in Chinese and English; the choice is stored in
``bridge_config.json`` and can be changed while the bridge is running.
"""

from __future__ import annotations

import ctypes
import queue
import tkinter as tk
from dataclasses import dataclass, replace
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from . import protocol, vport
from .bridge import (AUTO_CHANNEL, BOTH_CHANNELS, Bridge, BridgeConfig,
                     PyserialTransport)
from .vport_agent import AgentSession
from .zlg_backend import active_channels, probe_channels

APP_DIR = Path(__file__).resolve().parents[1]
CONFIG_PATH = APP_DIR / "bridge_config.json"
TRACE_PATH = APP_DIR / "notes" / "app_records.log"

DEFAULT_SDK = APP_DIR.parent / "docs" / "python"


def default_sdk_dir() -> Path:
    """First existing candidate for the ZLG SDK directory.

    Either ``<parent>/docs/python`` (this repository layout) or
    ``<package>/docs/python`` (SDK copied next to the bridge files), so the
    package also works when it is unzipped somewhere else.
    """
    for candidate in (APP_DIR.parent / "docs" / "python",
                      APP_DIR / "docs" / "python",
                      APP_DIR / "sdk"):
        if (candidate / "zlgcan.py").exists():
            return candidate
    return DEFAULT_SDK
BAUD_RATES = ["2400", "4800", "9600", "10417", "14400", "19200"]

LANGUAGES = [("中文", "zh"), ("English", "en")]

_MUTEX_NAME = "Global\\ZLG_LIN_Bridge_GUI"
_mutex_handle: int | None = None

STRINGS: dict[str, dict[str, str]] = {
    "zh": {
        "title": "ZLG USBCANFD LIN <-> CAN_LIN_Tool 桥接",
        "language": "语言",
        "config": "配置",
        "sdk": "ZLG SDK 目录",
        "browse": "浏览...",
        "bridge_port": "桥接 COM 口",
        "refresh": "刷新",
        "channel": "ZLG 通道",
        "baud": "LIN 波特率",
        "mode": "模式",
        "checksum": "校验方式",
        "echo": "向软件回显发送帧",
        "raw": "记录原始串口字节",
        "pid": "发送 PID 模式",
        "auto_pair": "自动创建虚拟串口对（启动时）",
        "pairs_hint": "本窗口关闭后虚拟串口自动消失",
        "app_port": "软件侧端口",
        "app_port_hint": "<- 在 CAN_LIN_Tool 里打开这个口",
        "detect": "检测 LIN 通道",
        "detect_hint": "被动监听 LIN0/LIN1 约 1 秒",
        "detect_none": "LIN0 / LIN1 上都没有收到数据",
        "detect_both": "LIN0 和 LIN1 上都有数据",
        "detect_one": "LIN{n} 上有数据",
        "trace": "保存 APP/RX 记录（调试）",
        "trace_hint": "notes\\app_records_lin*.log",
        "start": "启动桥接",
        "stop": "停止桥接",
        "clear": "清除从写数据",
        "stopped": "已停止",
        "detecting": "正在检测 LIN 通道...",
        "running": "运行中 - 请在 CAN_LIN_Tool 中打开 {ports}",
        "cleared": "已清除 {count} 条从写数据",
        "log": "日志",
        "stats": "软件帧 {app}  发送 {tx}  接收 {rx}  错误 {err}  CAN忽略 {can}",
        "stats_dropped": "  丢弃 {dropped}",
        "stats_bad_crc": "  校验重算 {count}",
        "hint": (
            "自动模式：点启动会创建虚拟串口，效果就像插上一个新设备"
            "（LIN0 -> COM40/41，LIN1 -> COM42/43）。\n"
            "如果 COM40/41 已被其它设备占用，会自动顺延到下一个空闲的偶数对，日志里会写明用的是哪一组。\n"
            "点停止、关闭本窗口、甚至强制结束进程，虚拟串口都会像拔掉设备一样消失。\n"
            "ZLG 通道：0 / 1 / 双通道 / 自动。双通道 = 同一进程同时跑 LIN0 和 LIN1；"
            "自动 = 先探测哪个通道有数据就用哪个。"
        ),
        "already_title": "程序已在运行",
        "already_text": (
            "已经有一个桥接窗口在运行了。\n\n"
            "USBCANFD-200U 同一时间只能被一个程序使用，请先关闭另一个窗口。\n\n"
            "要同时使用 LIN0 和 LIN1，请在一个窗口里把「ZLG 通道」设为「双通道」，"
            "它会创建两组虚拟串口（LIN0 用 COM40，LIN1 用 COM42）。"
        ),
        "start_failed": "启动失败",
        "err_sdk": "ZLG SDK 目录不存在",
        "err_both_needs_auto": "双通道需要两组虚拟串口，请勾选「自动创建虚拟串口对」。",
        "err_com0com": (
            "com0com 没有安装，无法创建虚拟串口。\n"
            "请先安装 com0com-3.0.0.0-i386-and-x64-signed.zip，"
            "或取消勾选「自动创建虚拟串口对」后手动选择端口。"
        ),
        "err_detect_busy": "请先停止桥接，再检测 LIN 通道",
        "leftovers": "发现上次运行残留的虚拟串口 {pairs}，点启动时会自动清除。",
        "preparing": "正在准备 {count} 组虚拟串口（会弹一次 UAC）...",
        "port_list": "串口：{ports}   | com0com 串口对：{pairs}",
        "none": "（无）",
        "starting_bridge": "正在启动 LIN{channel} 的桥接，串口 {port} ...",
        "removing_pairs": "正在移除虚拟串口（不会再弹 UAC）...",
        "removed_pairs": "虚拟串口已移除",
        "remove_failed": "移除虚拟串口失败：{error}",
        "no_traffic": "没有检测到 LIN 数据，先按 LIN{channel} 启动。请检查 12V 供电和接线。",
        "both_traffic": "两个通道都有数据 - 同时启动",
        "clear_failed": "[LIN{channel}] 清除失败：{error}",
        "stop_failed": "[LIN{channel}] 停止失败：{error}",
        "mode_master": "主站",
        "mode_slave": "从站",
        "checksum_enhanced": "增强",
        "checksum_classic": "经典",
        "channel_both": "双通道",
        "channel_auto": "自动",
    },
    "en": {
        "title": "ZLG USBCANFD LIN <-> CAN_LIN_Tool bridge",
        "language": "Language",
        "config": "Configuration",
        "sdk": "ZLG SDK directory",
        "browse": "Browse...",
        "bridge_port": "Bridge COM port",
        "refresh": "Refresh",
        "channel": "ZLG channel",
        "baud": "LIN baud",
        "mode": "Mode",
        "checksum": "Checksum",
        "echo": "Echo TX data frames to app",
        "raw": "Log raw serial bytes",
        "pid": "TX PID mode",
        "auto_pair": "Auto com0com pair (create on start)",
        "pairs_hint": "pairs disappear when this window closes",
        "app_port": "App side port",
        "app_port_hint": "<- open this one in CAN_LIN_Tool",
        "detect": "Detect LIN channel",
        "detect_hint": "listens on LIN0/LIN1 for ~1s",
        "detect_none": "no LIN traffic on LIN0 or LIN1",
        "detect_both": "traffic on both LIN0 and LIN1",
        "detect_one": "traffic on LIN{n}",
        "trace": "Save APP/RX records (debug)",
        "trace_hint": "notes\\app_records_lin*.log",
        "start": "Start bridge",
        "stop": "Stop bridge",
        "clear": "Clear slave data",
        "stopped": "Stopped",
        "detecting": "Detecting LIN channel...",
        "running": "Running - open {ports} in CAN_LIN_Tool",
        "cleared": "Cleared {count} slave response(s)",
        "log": "Log",
        "stats": ("app {app}  TX {tx}  RX {rx}  err {err}  CAN-ignored {can}"),
        "stats_dropped": "  dropped {dropped}",
        "stats_bad_crc": "  crc-recomputed {count}",
        "hint": (
            "Auto mode: Start creates the virtual ports and they behave like a "
            "newly plugged-in adapter (LIN0 -> COM40/41, LIN1 -> COM42/43).\n"
            "If COM40/41 is already taken, the next free pair is used and the log "
            "says which one.\n"
            "Stop, closing this window or killing the process removes the ports "
            "again.\n"
            "ZLG channel: 0 / 1 / both / auto. 'both' drives LIN0+LIN1 at the same "
            "time (two virtual ports); 'auto' uses whatever carries traffic."
        ),
        "already_title": "Already running",
        "already_text": (
            "Another bridge window is already running.\n\n"
            "The USBCANFD-200U can only be used by one program, so close the "
            "other window first.\n\n"
            "To drive LIN0 and LIN1 at the same time, use 'ZLG channel: both' "
            "in one window - that opens two virtual ports (COM40 for LIN0, "
            "COM42 for LIN1)."
        ),
        "start_failed": "Bridge start failed",
        "err_sdk": "ZLG SDK directory does not exist",
        "err_both_needs_auto": ("Two LIN channels need two virtual ports, so "
                                "'both' requires 'Auto com0com pair'."),
        "err_com0com": (
            "com0com is not installed, so no virtual COM pair can be created.\n"
            "Install com0com-3.0.0.0-i386-and-x64-signed.zip, or untick "
            "'Auto com0com pair' and pick a port by hand."
        ),
        "err_detect_busy": "Stop the bridge before detecting the channel",
        "leftovers": ("Leftover virtual pair(s) from a previous run: {pairs} - "
                      "they will be removed automatically on Start."),
        "preparing": "Preparing {count} com0com pair(s) (one UAC prompt)...",
        "port_list": "COM ports: {ports}   | com0com pairs: {pairs}",
        "none": "(none)",
        "starting_bridge": "Starting bridge on LIN{channel} via {port}...",
        "removing_pairs": "Removing the virtual pair(s) (no UAC prompt)...",
        "removed_pairs": "Virtual pair(s) removed",
        "remove_failed": "Removing the virtual pair(s) failed: {error}",
        "no_traffic": ("No LIN traffic detected - starting on LIN{channel}. "
                       "Check 12 V/wiring."),
        "both_traffic": "Traffic on both channels - starting both",
        "clear_failed": "[LIN{channel}] clear failed: {error}",
        "stop_failed": "[LIN{channel}] stop failed: {error}",
        "mode_master": "master",
        "mode_slave": "slave",
        "checksum_enhanced": "enhanced",
        "checksum_classic": "classic",
        "channel_both": "both",
        "channel_auto": "auto",
    },
}


def acquire_single_instance() -> bool:
    """Return False when another bridge window is already running."""
    global _mutex_handle
    try:
        k32 = ctypes.windll.kernel32
        k32.CreateMutexW.restype = ctypes.c_void_p
        handle = k32.CreateMutexW(None, False, _MUTEX_NAME)
        if not handle:
            return True
        _mutex_handle = handle
        return k32.GetLastError() != 183      # ERROR_ALREADY_EXISTS
    except Exception:
        return True                           # never block on exotic failures


def channel_to_text(value: int) -> str:
    if value == AUTO_CHANNEL:
        return "auto"
    if value == BOTH_CHANNELS:
        return "both"
    return str(value)


def text_to_channel(text: str) -> int:
    """Accept English and Chinese tokens, plus the legacy "3"."""
    token = str(text).strip().lower()
    if token in ("auto", "自动", ""):
        return AUTO_CHANNEL
    if token in ("both", "双通道", "3"):
        return BOTH_CHANNELS
    return int(token) & 0x01


def text_to_master(text: str) -> bool:
    return str(text).strip().lower() in ("master", "主站")


def master_to_text(master: bool, lang: str) -> str:
    return STRINGS[lang]["mode_master" if master else "mode_slave"]


def text_to_checksum(text: str) -> int:
    token = str(text).strip().lower()
    if token in ("classic", "经典"):
        return protocol.STATUS_CLASSIC
    return protocol.STATUS_ENHANCED


def checksum_to_text(checksum: int, lang: str) -> str:
    key = "checksum_classic" if checksum == protocol.STATUS_CLASSIC \
        else "checksum_enhanced"
    return STRINGS[lang][key]


@dataclass
class Session:
    """One LIN channel with its own virtual port pair and bridge."""

    channel: int
    app_port: str
    bridge_port: str
    bridge: Bridge


class BridgeGui:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.geometry("1040x760")
        self.root.minsize(900, 620)

        self.cfg = BridgeConfig.load(CONFIG_PATH)
        if not self.cfg.sdk_dir or not Path(self.cfg.sdk_dir).exists():
            self.cfg.sdk_dir = str(default_sdk_dir())
        self.lang = self.cfg.language if self.cfg.language in STRINGS else "zh"

        self.sessions: list[Session] = []
        self._agent: AgentSession | None = None
        self._last_channel = self.cfg.zlg_channel if self.cfg.zlg_channel >= 0 else 0
        self.log_queue: queue.Queue[tuple[str, str]] = queue.Queue()

        # All state lives in StringVars created once, so switching the language
        # can rebuild the widgets without losing anything.
        self.lang_var = tk.StringVar(value=self._language_label())
        self.sdk_var = tk.StringVar(value=self.cfg.sdk_dir)
        self.port_var = tk.StringVar(value=self.cfg.serial_port)
        self.channel_var = tk.StringVar()
        self.baud_var = tk.StringVar(value=str(self.cfg.lin_baud))
        self.mode_var = tk.StringVar()
        self.chk_var = tk.StringVar()
        self.pid_var = tk.StringVar(value=self.cfg.tx_pid_mode)
        self.echo_var = tk.BooleanVar(value=self.cfg.echo_tx_frames)
        self.raw_var = tk.BooleanVar(value=self.cfg.log_raw)
        self.auto_vport_var = tk.BooleanVar(value=self.cfg.vport_auto)
        self.trace_var = tk.BooleanVar(value=bool(self.cfg.trace_path))
        self.app_port_var = tk.StringVar(value="-")
        self.detect_var = tk.StringVar(value="")
        self.status_var = tk.StringVar(value=self._t("stopped"))
        self.stats_var = tk.StringVar(value="")

        self._sync_widget_values()
        self.root.title(self._t("title"))
        self._build_ui()
        self._refresh_ports()
        self._on_auto_toggle()
        self._report_leftover_pairs()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(100, self._drain_log)

    # ------------------------------------------------------------------
    # Localisation helpers
    # ------------------------------------------------------------------

    def _t(self, key: str, **kwargs) -> str:
        text = STRINGS.get(self.lang, STRINGS["en"]).get(key, key)
        return text.format(**kwargs) if kwargs else text

    def _language_label(self) -> str:
        for label, code in LANGUAGES:
            if code == self.lang:
                return label
        return LANGUAGES[0][0]

    def _sync_widget_values(self) -> None:
        """Fill the combobox variables from the config in the current language."""
        self.channel_var.set(self._channel_display(self.cfg.zlg_channel))
        self.mode_var.set(master_to_text(self.cfg.master, self.lang))
        self.chk_var.set(checksum_to_text(self.cfg.checksum, self.lang))

    def _channel_display(self, value: int) -> str:
        if value == AUTO_CHANNEL:
            return self._t("channel_auto")
        if value == BOTH_CHANNELS:
            return self._t("channel_both")
        return str(value)

    def _on_language_change(self, _event=None) -> None:
        label = self.lang_var.get()
        code = dict((lbl, c) for lbl, c in LANGUAGES).get(label, "zh")
        if code == self.lang:
            return
        self._remember_channel()
        self.lang = code
        self.cfg.language = code
        self.cfg.save(CONFIG_PATH)
        self._rebuild_ui()

    def _remember_channel(self) -> None:
        """Keep the current combobox choice before the widgets are rebuilt."""
        try:
            self.cfg.zlg_channel = text_to_channel(self.channel_var.get())
            self.cfg.master = text_to_master(self.mode_var.get())
            self.cfg.checksum = text_to_checksum(self.chk_var.get())
        except Exception:
            pass

    def _rebuild_ui(self) -> None:
        log_text = self.log_text.get("1.0", "end-1c") if hasattr(self, "log_text") else ""
        for child in self.root.winfo_children():
            child.destroy()
        self.root.title(self._t("title"))
        self._sync_widget_values()
        self.lang_var.set(self._language_label())
        self._build_ui()
        self._on_auto_toggle()
        self._restore_buttons()
        if log_text:
            self.log_text.configure(state="normal")
            self.log_text.insert("end", log_text + "\n")
            self.log_text.see("end")
            self.log_text.configure(state="disabled")
        self._refresh_ports()

    def _restore_buttons(self) -> None:
        running = bool(self.sessions)
        self.start_btn.configure(state="disabled" if running else "normal")
        self.stop_btn.configure(state="normal" if running else "disabled")
        self.clear_btn.configure(state="normal" if running else "disabled")

    # ------------------------------------------------------------------
    # UI
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        pad = {"padx": 6, "pady": 4}
        top = ttk.LabelFrame(self.root, text=self._t("config"))
        top.pack(fill="x", padx=10, pady=(10, 4))

        ttk.Label(top, text=self._t("sdk")).grid(row=0, column=0, sticky="w", **pad)
        ttk.Entry(top, textvariable=self.sdk_var, width=70).grid(
            row=0, column=1, columnspan=3, sticky="we", **pad)
        ttk.Button(top, text=self._t("browse"), command=self._browse_sdk).grid(
            row=0, column=4, **pad)

        ttk.Label(top, text=self._t("bridge_port")).grid(
            row=1, column=0, sticky="w", **pad)
        self.port_combo = ttk.Combobox(top, textvariable=self.port_var, width=14,
                                       state="readonly")
        self.port_combo.grid(row=1, column=1, sticky="w", **pad)
        ttk.Button(top, text=self._t("refresh"), command=self._refresh_ports).grid(
            row=1, column=2, sticky="w", **pad)

        ttk.Label(top, text=self._t("channel")).grid(
            row=1, column=3, sticky="e", **pad)
        ttk.Combobox(top, textvariable=self.channel_var, width=9, state="readonly",
                     values=["0", "1", self._t("channel_both"),
                             self._t("channel_auto")]).grid(
            row=1, column=4, sticky="w", **pad)

        ttk.Label(top, text=self._t("baud")).grid(row=2, column=0, sticky="w", **pad)
        ttk.Combobox(top, textvariable=self.baud_var, values=BAUD_RATES, width=12,
                     state="readonly").grid(row=2, column=1, sticky="w", **pad)

        ttk.Label(top, text=self._t("mode")).grid(row=2, column=3, sticky="e", **pad)
        ttk.Combobox(top, textvariable=self.mode_var, width=10, state="readonly",
                     values=[self._t("mode_master"),
                             self._t("mode_slave")]).grid(
            row=2, column=4, sticky="w", **pad)

        ttk.Label(top, text=self._t("checksum")).grid(
            row=3, column=0, sticky="w", **pad)
        ttk.Combobox(top, textvariable=self.chk_var, width=12, state="readonly",
                     values=[self._t("checksum_enhanced"),
                             self._t("checksum_classic")]).grid(
            row=3, column=1, sticky="w", **pad)

        ttk.Checkbutton(top, text=self._t("echo"), variable=self.echo_var).grid(
            row=3, column=3, columnspan=2, sticky="w", **pad)

        ttk.Checkbutton(top, text=self._t("raw"), variable=self.raw_var).grid(
            row=4, column=3, columnspan=2, sticky="w", **pad)

        ttk.Label(top, text=self._t("pid")).grid(row=4, column=0, sticky="w", **pad)
        ttk.Combobox(top, textvariable=self.pid_var, values=["full", "id"],
                     width=12, state="readonly").grid(
            row=4, column=1, sticky="w", **pad)

        ttk.Checkbutton(top, text=self._t("auto_pair"),
                        variable=self.auto_vport_var,
                        command=self._on_auto_toggle).grid(
            row=5, column=0, columnspan=2, sticky="w", **pad)
        ttk.Label(top, text=self._t("pairs_hint"),
                  foreground="#555").grid(row=5, column=3, columnspan=2,
                                          sticky="w", **pad)

        ttk.Label(top, text=self._t("app_port")).grid(
            row=6, column=0, sticky="w", **pad)
        ttk.Label(top, textvariable=self.app_port_var, foreground="#a30",
                  font=("Consolas", 11, "bold")).grid(
            row=6, column=1, sticky="w", **pad)
        ttk.Label(top, text=self._t("app_port_hint"), foreground="#555").grid(
            row=6, column=3, columnspan=2, sticky="w", **pad)

        ttk.Button(top, text=self._t("detect"),
                   command=self._detect_channel_clicked).grid(
            row=7, column=0, columnspan=2, sticky="w", **pad)
        ttk.Label(top, textvariable=self.detect_var, foreground="#555").grid(
            row=7, column=3, columnspan=2, sticky="w", **pad)
        if not self.detect_var.get():
            self.detect_var.set(self._t("detect_hint"))

        ttk.Checkbutton(top, text=self._t("trace"),
                        variable=self.trace_var).grid(
            row=8, column=0, columnspan=2, sticky="w", **pad)
        ttk.Label(top, text=self._t("trace_hint"), foreground="#555").grid(
            row=8, column=3, columnspan=2, sticky="w", **pad)

        ttk.Label(top, text=self._t("language")).grid(
            row=9, column=0, sticky="w", **pad)
        combo = ttk.Combobox(top, textvariable=self.lang_var, width=10,
                             state="readonly",
                             values=[label for label, _ in LANGUAGES])
        combo.grid(row=9, column=1, sticky="w", **pad)
        combo.bind("<<ComboboxSelected>>", self._on_language_change)

        top.columnconfigure(1, weight=1)
        top.columnconfigure(3, weight=1)

        actions = ttk.Frame(self.root)
        actions.pack(fill="x", padx=10, pady=4)
        self.start_btn = ttk.Button(actions, text=self._t("start"),
                                    command=self._start)
        self.start_btn.pack(side="left", padx=(0, 6))
        self.stop_btn = ttk.Button(actions, text=self._t("stop"),
                                   command=self._stop, state="disabled")
        self.stop_btn.pack(side="left", padx=(0, 6))
        self.clear_btn = ttk.Button(actions, text=self._t("clear"),
                                    command=self._clear_slave_data,
                                    state="disabled")
        self.clear_btn.pack(side="left", padx=(0, 12))
        ttk.Label(actions, textvariable=self.status_var,
                  foreground="#055").pack(side="left")
        ttk.Label(actions, textvariable=self.stats_var).pack(side="right")

        log_frame = ttk.LabelFrame(self.root, text=self._t("log"))
        log_frame.pack(fill="both", expand=True, padx=10, pady=(4, 10))
        self.log_text = tk.Text(log_frame, height=24, wrap="none", state="disabled",
                                font=("Consolas", 9))
        yscroll = ttk.Scrollbar(log_frame, orient="vertical",
                                command=self.log_text.yview)
        xscroll = ttk.Scrollbar(log_frame, orient="horizontal",
                                command=self.log_text.xview)
        self.log_text.configure(yscrollcommand=yscroll.set,
                                xscrollcommand=xscroll.set)
        self.log_text.grid(row=0, column=0, sticky="nsew")
        yscroll.grid(row=0, column=1, sticky="ns")
        xscroll.grid(row=1, column=0, sticky="ew")
        log_frame.rowconfigure(0, weight=1)
        log_frame.columnconfigure(0, weight=1)

        ttk.Label(self.root, text=self._t("hint"), foreground="#555",
                  justify="left").pack(fill="x", padx=10, pady=(0, 6))

        if self.sessions:
            self._restore_buttons()

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def _browse_sdk(self) -> None:
        path = filedialog.askdirectory(initialdir=self.sdk_var.get() or str(APP_DIR))
        if path:
            self.sdk_var.set(path)

    def _refresh_ports(self) -> None:
        ports = []
        try:
            from serial.tools import list_ports
            ports = [p.device for p in list_ports.comports()]
        except Exception:
            ports = []
        # pyserial skips com0com ports (custom device class) - add them back.
        for number in vport.system_ports():
            name = f"COM{number}"
            if name not in ports:
                ports.append(name)
        ports.sort(key=lambda p: int(p[3:]) if p[3:].isdigit() else 9999)
        self.port_combo["values"] = ports
        if self.port_var.get() not in ports and ports:
            self.port_var.set(ports[0])
        pairs = ", ".join(str(p) for p in vport.list_pairs()) or self._t("none")
        self._log("info", self._t(
            "port_list",
            ports=", ".join(ports) if ports else self._t("none"),
            pairs=pairs))

    def _on_auto_toggle(self) -> None:
        auto = bool(self.auto_vport_var.get())
        self.port_combo.configure(state="disabled" if auto else "readonly")

    def _collect_config(self) -> BridgeConfig:
        self.cfg.sdk_dir = self.sdk_var.get().strip()
        self.cfg.serial_port = self.port_var.get().strip()
        self.cfg.zlg_channel = text_to_channel(self.channel_var.get())
        self.cfg.lin_baud = int(self.baud_var.get())
        self.cfg.master = text_to_master(self.mode_var.get())
        self.cfg.checksum = text_to_checksum(self.chk_var.get())
        self.cfg.echo_tx_frames = bool(self.echo_var.get())
        self.cfg.log_raw = bool(self.raw_var.get())
        self.cfg.tx_pid_mode = self.pid_var.get()
        self.cfg.vport_auto = bool(self.auto_vport_var.get())
        self.cfg.vport_keep = False
        self.cfg.trace_path = str(TRACE_PATH) if self.trace_var.get() else ""
        self.cfg.language = self.lang
        self.cfg.save_path = str(CONFIG_PATH)
        return self.cfg

    # ------------------------------------------------------------------
    # com0com pairs
    # ------------------------------------------------------------------

    def _report_leftover_pairs(self) -> None:
        """Warn about pairs a previous run left behind (the agent clears them)."""
        if not self.cfg.vport_auto:
            return
        try:
            stale = [pair for pair in vport.list_pairs()
                     if pair.is_enabled and min(pair.ports) >= self.cfg.vport_base]
        except Exception:
            return
        if stale:
            self._log("warn", self._t(
                "leftovers", pairs=", ".join(str(p) for p in stale)))

    def _prepare_pairs(self, channels: list[int]) -> list[tuple[str, str]]:
        """Return ``[(app_port, bridge_port), ...]``, one entry per channel."""
        cfg = self.cfg
        if not cfg.vport_auto:
            if len(channels) != 1:
                raise ValueError(self._t("err_both_needs_auto"))
            self.app_port_var.set("-")
            return [("", cfg.serial_port)]

        if not vport.is_installed():
            raise ValueError(self._t("err_com0com"))

        self._log("info", self._t("preparing", count=len(channels)))
        agent = AgentSession(base=cfg.vport_base, count=len(channels),
                             app_first=True, cleanup_stale=True)
        try:
            pairs = agent.start(self._log)
        except Exception:
            agent.kill()
            raise
        self._agent = agent
        # install_pair(COM40, COM41) -> app side COM40, bridge side COM41.
        return [(pair.a_name, pair.b_name) for pair in pairs]

    def _release_pairs(self) -> None:
        self.app_port_var.set("-")
        agent, self._agent = self._agent, None
        if agent is None:
            return
        self._log("info", self._t("removing_pairs"))
        try:
            agent.stop(self._log)
        except Exception as exc:
            self._log("error", self._t("remove_failed", error=exc))

    # ------------------------------------------------------------------
    # Channel detection
    # ------------------------------------------------------------------

    def _detect_channel_clicked(self) -> None:
        try:
            busy = self._detect_channels()
        except Exception as exc:
            self.detect_var.set(str(exc).splitlines()[0])
            self._log("error", str(exc))
            return
        if len(busy) == 1:
            self.channel_var.set(self._channel_display(busy[0]))
        elif len(busy) > 1:
            self.channel_var.set(self._t("channel_both"))

    def _detect_channels(self) -> list[int]:
        """Listen on LIN0/LIN1 and return the channels that carry traffic."""
        if self.sessions:
            raise ValueError(self._t("err_detect_busy"))
        sdk = self.sdk_var.get().strip()
        if not sdk or not Path(sdk).exists():
            raise ValueError(self._t("err_sdk"))
        baud_text = str(self.baud_var.get()).strip()
        baud = int(baud_text) if baud_text.isdigit() else 19200
        checksum = text_to_checksum(self.chk_var.get())
        self.status_var.set(self._t("detecting"))
        self.root.update_idletasks()
        self._log("info", "Probing LIN0 and LIN1 (passive, ~1 s)...")
        try:
            results = probe_channels(sdk, baud=baud, checksum=checksum,
                                     log=self._log)
        finally:
            if not self.sessions:
                self.status_var.set(self._t("stopped"))
        busy = active_channels(results)
        if not busy:
            self.detect_var.set(self._t("detect_none"))
        elif len(busy) > 1:
            self.detect_var.set(self._t("detect_both"))
        else:
            self._last_channel = busy[0]
            self.detect_var.set(self._t("detect_one", n=busy[0]))
        return busy

    def _resolve_channels(self, cfg: BridgeConfig) -> list[int]:
        value = cfg.zlg_channel
        if value == BOTH_CHANNELS:
            return [0, 1]
        if value == AUTO_CHANNEL:
            busy = self._detect_channels()
            if not busy:
                self._log("warn", self._t("no_traffic", channel=self._last_channel))
                return [self._last_channel]
            if len(busy) > 1:
                self._log("info", self._t("both_traffic"))
                self.channel_var.set(self._t("channel_both"))
                return [0, 1]
            self.channel_var.set(self._channel_display(busy[0]))
            return busy
        return [value]

    # ------------------------------------------------------------------
    # Start / stop
    # ------------------------------------------------------------------

    def _start(self) -> None:
        if self.sessions:
            return
        try:
            cfg = self._collect_config()
            if not cfg.sdk_dir or not Path(cfg.sdk_dir).exists():
                raise ValueError(self._t("err_sdk"))
            channels = self._resolve_channels(cfg)
            prepared = self._prepare_pairs(channels)
            cfg.save(CONFIG_PATH)

            started: list[Session] = []
            for channel, (app_port, bridge_port) in zip(channels, prepared):
                session_cfg = replace(cfg, zlg_channel=channel,
                                      serial_port=bridge_port)
                self._log("info", self._t("starting_bridge", channel=channel,
                                          port=bridge_port))
                session = Session(
                    channel=channel, app_port=app_port, bridge_port=bridge_port,
                    bridge=Bridge(
                        session_cfg,
                        serial_port=PyserialTransport(bridge_port,
                                                      cfg.serial_baud),
                        log=self._channel_logger(channel),
                    ),
                )
                try:
                    session.bridge.start()
                except Exception:
                    session.bridge.stop()
                    raise
                started.append(session)
            self.sessions = started

            app_ports = " / ".join(f"{s.app_port} (LIN{s.channel})"
                                   for s in self.sessions)
            self.app_port_var.set(app_ports or "-")
            self.status_var.set(self._t("running", ports=app_ports))
            self._restore_buttons()
        except Exception as exc:
            for session in self.sessions:
                self._stop_session(session)
            self.sessions = []
            self.status_var.set(self._t("stopped"))
            self._log("error", str(exc))
            self._release_pairs()
            messagebox.showerror(self._t("start_failed"), str(exc))

    def _stop_session(self, session: Session) -> None:
        try:
            session.bridge.stop()
        except Exception as exc:
            self._log("error", self._t("stop_failed", channel=session.channel,
                                       error=exc))

    def _stop(self) -> None:
        for session in self.sessions:
            self._stop_session(session)
        self.sessions = []
        self.status_var.set(self._t("stopped"))
        self.stats_var.set("")
        self._restore_buttons()
        self._release_pairs()

    def _clear_slave_data(self) -> None:
        if not self.sessions:
            return
        total = 0
        for session in self.sessions:
            try:
                ids = session.bridge.clear_publishes()
            except Exception as exc:
                self._log("error", self._t("clear_failed",
                                           channel=session.channel, error=exc))
                continue
            total += len(ids)
        self._log("info", self._t("cleared", count=total))
        self.status_var.set(self._t("cleared", count=total))

    def _on_close(self) -> None:
        try:
            self._stop()
        finally:
            self.root.destroy()

    # ------------------------------------------------------------------
    # Logging
    # ------------------------------------------------------------------

    def _channel_logger(self, channel: int):
        def log(level: str, text: str) -> None:
            self.log_queue.put((level, f"[LIN{channel}] {text}"))
        return log

    def _log(self, level: str, text: str) -> None:
        self.log_queue.put((level, text))

    def _drain_log(self) -> None:
        try:
            while True:
                level, text = self.log_queue.get_nowait()
                self._append(level, text)
        except queue.Empty:
            pass
        if self.sessions:
            stats = {key: 0 for key in
                     ("app_frames", "lin_tx", "lin_rx", "errors", "can_ignored",
                      "app_dropped", "checksum_mismatch")}
            for session in self.sessions:
                for key in stats:
                    stats[key] += session.bridge.stats.get(key, 0)
            text = self._t("stats", app=stats["app_frames"], tx=stats["lin_tx"],
                           rx=stats["lin_rx"], err=stats["errors"],
                           can=stats["can_ignored"])
            if stats["app_dropped"]:
                text += self._t("stats_dropped", dropped=stats["app_dropped"])
            if stats["checksum_mismatch"]:
                text += self._t("stats_bad_crc",
                                count=stats["checksum_mismatch"])
            self.stats_var.set(text)
        self.root.after(100, self._drain_log)

    def _append(self, level: str, text: str) -> None:
        self.log_text.configure(state="normal")
        self.log_text.insert("end", f"[{level.upper():5}] {text}\n")
        # Keep the log bounded.
        if int(self.log_text.index("end-1c").split(".")[0]) > 5000:
            self.log_text.delete("1.0", "500.0")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")


def main() -> None:
    root = tk.Tk()
    if not acquire_single_instance():
        root.withdraw()
        lang = BridgeConfig.load(CONFIG_PATH).language
        strings = STRINGS.get(lang, STRINGS["en"])
        messagebox.showerror(strings["already_title"], strings["already_text"])
        root.destroy()
        return
    BridgeGui(root)
    root.mainloop()


if __name__ == "__main__":
    main()
