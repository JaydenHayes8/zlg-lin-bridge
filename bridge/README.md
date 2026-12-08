# CAN_LIN_Tool V6.0 ↔ ZLG USBCANFD-200U LIN 桥

这个目录是“虚拟串口协议桥”的可运行原型：让现有 `CAN_LIN_Tool V6.0` 通过一个虚拟 COM 口，间接使用 ZLG USBCANFD-200U 的隔离 LIN 接口。

```
CAN_LIN_Tool V6.0  ──COM40──┐
                            │  com0com 虚拟串口对（自动建/删）
桥接程序            ──COM41──┘
      │
      └── zlgcan.dll ── USBCANFD-200U ── LIN 总线
```

> 状态：协议编解码、ZLG 后端、桥接状态机、GUI、模拟器、单元测试已完成；
> **虚拟串口自动管理已在真机验证**（com0com 签名版 + UAC 建删）；
> 与 `CAN_LIN_Tool V6.0` 的真实握手仍待抓包确认（见 6.1）。

---

## 1. 目录

```
zlg_lin_bridge/
  protocol.py       # 小工具 13/16/6/2 字节协议
  zlg_backend.py    # zlgcan.dll 的 LIN 封装
  bridge.py         # 串口 <-> ZLG 翻译
  gui.py            # Tkinter 界面
  cli.py            # 命令行
tools/
  converter_sim.py  # 模拟小工具调试器，抓 App 串口行为
  probe_backend.py  # 无硬件时检查 SDK 加载
tests/
  test_protocol.py
  test_bridge.py
```

---

## 2. 依赖

- Windows 10/11 x64
- Python 3.10+（本机 3.13）
- `pyserial`
- 周立功 SDK：`..\docs\python`（`zlgcan.py`、`zlgcan.dll`、`kerneldlls\`）
- **com0com 3.0.0.0 签名版**（虚拟串口对，见第 4 节）
- USBCANFD-200U，固件支持 LIN

安装 Python 依赖：

```powershell
python -m pip install pyserial
```

---

## 3. 硬件准备（U200）

1. U200 的 LIN 接口是 4P：**GND、VBAT、LIN0、LIN1**，不是 DB9 的 CAN 引脚。
2. **V1.05 内置 12V**：使用内置 12V 时，接 **LIN0/LIN1 + GND，不接 VBAT**；如果 VBAT 有外部 12V 接入，LIN 供电会自动切到 VBAT。内置 12V 只适合少量从站，不要给整车 ECU 大电流供电。
3. **V1.05 主机模式内置软件使能上拉**，无需外接 1 kΩ；只有 200U V1.03 / 100U V1.02 及更早版本才需要外接 1 kΩ（串二极管）到 VBAT。
4. **12V 使能**：手册没有软件开关，SDK/设备 XML 里也没有 `12v_enable` 属性；U200 的内置 12V 是自动/自动切换。小工具的“12V 使能”命令无法直接映射，需要外加继电器或程控电源。
5. 先用 ZLG 自己的 `..\docs\python\lin.py` 做 LIN0↔LIN1 自测，确认 `ZCAN_InitLIN`/`ZCAN_StartLIN` 成功；LIN 需要支持 LIN 的固件。

---

## 4. 安装 com0com（一次），之后虚拟端口自动管理

### 4.1 必须用签名版

CHANGELOG 里说的 `choco install com0com` 装的是 **unsigned** 包，在 64 位 Windows 上
`setupc install` 会报：

```
UpdateDriverForPlugAndPlayDevices(...)
ERROR: 0xE000022F
Install not completed!
```

`0xE000022F` = `SPAPI_E_NO_CATALOG_FOR_OEM_INF`，意思是这个 INF 没有签名目录，
跟 Windows 策略无关。换成官方签名包就正常：

```
com0com-3.0.0.0-i386-and-x64-signed.zip
  -> Setup_com0com_v3.0.0.0_W7_x64_signed.exe   (管理员运行)
```

签名者应为 `CN=CyberCircuits`。装好后 `Get-Service com0com` 应为 `Running`，
设备管理器出现 `com0com - bus for serial port pair emulator`。

> 本机已按此方式装好并验证（COM20↔COM21 回环、40↔41 动态建删均通过）。

### 4.2 自动模式（默认，推荐）

GUI 里勾选 **Auto com0com pair (create on start)** 后：

| 动作 | 行为 |
|---|---|
| 点 **Start bridge** | 弹 **一次** UAC → 建好端口对 → 界面 **App side port** 显示软件侧端口 |
| 点 **Stop bridge** | 端口对删除（**不再弹 UAC**） |
| 关闭窗口 | 同上，端口对删除 |
| 任务管理器强杀 / 崩溃 | 提权代理发现父进程消失 → 自动删除端口对后退出 |
| 上次异常残留 | 下次 Start 时自动清掉，不会越积越多 |

端口号是**固定规则**，不是随机找空号：

| 通道 | 正常 | 被占用时 |
|---|---|---|
| LIN0 | `COM40` / `COM41` | 顺延到下一个空闲偶数对，例如 `COM42`/`COM43` |
| LIN1 | `COM42` / `COM43` | `COM44` / `COM45` |

被占用的情况会在日志里写明：`COM40/COM41 is already in use, using COM42/COM43 instead`。

实现方式：`vport_agent.py` 是一个**提权常驻代理**。它负责建端口，然后守着 GUI 进程；
GUI 停止或消失时由它删除端口。所以整个会话只弹一次 UAC，且端口一定不会比 GUI 活得久。

### 4.3 手动模式

取消勾选自动模式，自己用 com0com 的 Setup 建一对端口（例如 `COM10`/`COM11`），
然后在 **Bridge COM port** 里选桥接侧那个，CAN_LIN_Tool 选另一个。

> com0com 的端口对是"交叉"的：写 `COM40` 的数据从 `COM41` 读出，反之亦然。

---

## 5. 运行桥接

### 5.1 GUI（推荐）

```powershell
cd C:\Users\yepei\PlatformIO\TEST\ZLG_LIN\bridge
python -m zlg_lin_bridge.gui
```

- `ZLG SDK directory`：默认 `..\docs\python`
- **Auto com0com pair**：默认勾选，端口对自动建/删（见 4.2）
- `Bridge COM port`：只在取消自动模式时手动选
- `语言 / Language`：中文 ↔ English，运行中也能切，选择记在 `bridge_config.json`
- `ZLG channel`：`0` / `1` / **双通道(both)** / `自动(auto)`
  - **双通道** = 同一进程同时跑 LIN0 + LIN1，两组虚拟串口，日志带 `[LIN0]`/`[LIN1]` 前缀；
    设备句柄只打开一次，两个通道共用
  - `auto` 只在启动时旁听 LIN0+LIN1 约 1 秒，仅当**只有一路**有报文时才自动采用
  - 一个 U200 只能被一个进程占用，所以再开一个 GUI 会被拦下并提示用「双通道」
- `Detect LIN channel` 按钮：随时旁听两路并报告各自帧数/ID（不发任何报文，不影响总线上已有主站）
- `LIN baud`：与小工具一致（2400/4800/9600/10417/14400/19200）
- `Mode`：主站 / 从站。实测结论：**主站模式是超集** —— 能接收、能主动发帧、也能用从写应答；
  从站模式只能接收和应答，**不能主动发起帧**。所以想做"混用"（既收又发还应答）就用**主站**。
  前提是同一条总线上只能有它这一个主站；如果还有别的真实主站在发帧，两边都设主站会冲突。
- `Checksum`：enhanced/classic。必须与总线一致，否则小工具会显示"校验错误"
- `Clear slave data` 按钮：一键清掉所有已登记的从机应答
- `TX PID mode`：默认 `full`（PID 含奇偶校验位）；若实测发现 ZLG 固件只接受 6 位 ID，可切到 `id`
- 点 **Start bridge** → 看 **App side port** 显示的端口号（例如 `COM40`）
- 打开 `CAN_LIN_Tool V6.0`，选那个 **App side port**，点连接，切到 LIN 选项卡，设置同样的波特率/主从

### 5.2 命令行

```powershell
cd C:\Users\yepei\PlatformIO\TEST\ZLG_LIN\bridge
python -m zlg_lin_bridge.cli --list-ports        # 会标出 com0com 端口和端口对
python -m zlg_lin_bridge.cli --detect-channel    # 旁听 LIN0/LIN1，报告各自帧数和 ID
python -m zlg_lin_bridge.cli --port COM41 --channel 1 --baud 19200
python -m zlg_lin_bridge.cli --port COM41 --slave --baud 19200
python -m zlg_lin_bridge.cli --port COM41 --channel auto --slave   # 单路有报文时才自动选
```

按 `Ctrl+C` 停止。命令行不做虚拟端口自动管理，需要先手工建对。

> `--detect-channel` 的输出形如：
>
> ```
> [INFO ] LIN0: 0 data / 0 error frames, IDs -
> [INFO ] LIN1: 25 data / 0 error frames, IDs 0x1A
> active channel: LIN1
> ```

### 5.3 配置文件

GUI 会把设置保存到 `bridge/bridge_config.json`。`sdk_dir`、`serial_port`、`zlg_channel`、`lin_baud`、`master`、`checksum` 等都可改。

---

## 6. 首次验证步骤

### 6.0 已经验证过的部分（本机）

| 项 | 结果 |
|---|---|
| `zlgcan.dll` 打开 USBCANFD-200U | OK：HW V3.03 / FW V2.56 / SN 5CC5B65E60B605E4FDA0 |
| `ZCAN_InitLIN` + `ZCAN_StartLIN`（主、从） | 都 OK |
| com0com 签名驱动 | OK，无 Code 52 |
| 自动建/删端口对 | OK：自动挑 `COM40`/`COM41`，删除后设备管理器干净 |
| 端到端链路（串口字节 → 桥接 → 200U 发 LIN） | OK：`APP> 02 02 01 11 22 ...` → `LIN TX ID 0x01 11 22`，设备回声也收到 |
| 实卡旁听两路 | OK：转换器主站在 **LIN1** 上持续发帧（`ID 0x1A 92 FF`），LIN0 为 0 帧 |
| 完整接收链路（LIN1 → 桥接 → 虚拟 COM） | OK：10 s 内虚拟串口收到 457 条记录，`lin_rx=457, errors=0` |
| 通道自动探测（`--detect-channel`） | OK：输出 `LIN1: 25 data / 0 error frames, IDs 0x1A` → `active channel: LIN1` |
| 虚拟端口对生命周期 | OK：Stop / 关窗 / **强杀进程** 后 `COM40/41`、`COM42/43` 全部消失，无残留代理进程 |
| 同进程双通道 | OK：LIN0 + LIN1 同时启动，设备句柄共享一次 `ZCAN_OpenDevice` |
| 内部 1k 上拉 | OK：`ZCAN_SetValue("1/lin_initenal_resistance","1")` 返回 1，日志打印 `Internal 1k LIN pull-up enabled` |
| 从写（从机应答）端到端 | OK：小工具格式的记录 → `LIN slave publish ID 0x24` → 总线上出现 `LIN TX echo` |
| 记录字段顺序 | 实测确认两个方向**字段顺序不同**（见 6.4），已按实测解析 |

### 6.1 抓小工具的串口行为（关键，无 U200 也能做）

目的：确认小工具连接时到底发了什么，尤其是未文档化的握手。

1. 先让 CAN_LIN_Tool 之外没有程序占用端口对。手工建一对（例如 `COM40`/`COM41`），
   或在 GUI 里勾 `Keep pair after stop` 启动再停止一次，留下端口对。
2. 起模拟器：

```powershell
cd C:\Users\yepei\PlatformIO\TEST\ZLG_LIN\bridge
python tools\converter_sim.py --port COM41 --record capture.hex
```

3. 打开 CAN_LIN_Tool，选 **COM40**，点连接，切 LIN，设置波特率。
4. 终端会打印 `APP> ...` 原始字节和解析结果，`capture.hex` 里是全部原始字节。

把 `capture.hex` 或终端输出保存下来；如果出现未知帧/握手，桥接程序需要补处理。

### 6.2 无 U200 的桥接回环

桥接必须接 ZLG 设备才能启动。如果只想验证串口/协议，用 6.1 的模拟器；桥接的协议层由单元测试覆盖。

### 6.3 接 U200

1. 关掉模拟器（释放端口）。
2. 启动 `python -m zlg_lin_bridge.gui`，勾自动端口对，点 Start，记下 **App side port**。
3. 小工具选那个端口，连接，主站 19200。
4. 若不确定线接在 LIN0 还是 LIN1：先关掉桥接，点 `Detect LIN channel`（或
   `python -m zlg_lin_bridge.cli --detect-channel`），它会告诉你哪一路有帧、帧 ID 是什么。
5. 小工具发一帧 `ID=0x01, Data=11 22`，用示波器/第二 LIN 节点看总线。
6. 小工具接收窗口应能看到从机响应。

**接线**（两个设备对测，无实车时）：

- 共 GND：转换器 GND ↔ U200 GND
- 转换器 LIN ↔ U200 LIN0 或 LIN1（按实测选通道，本机实测在 **LIN1**）
- 转换器 12V 是**输入**，不能和 U200 的 VBAT（同为输入）对接来"供电"：
  转换器需要独立 12 V 电源，与 U200 共地
- 主站模式需要总线上有上拉；U200 内置软件使能上拉（见第 3 节）

### 6.4 串口记录的字段顺序（实测，重要）

两个方向的 LIN 数据记录字段顺序**不一样**，这是之前"能收不能发"的根因：

| 方向 | 布局 |
|---|---|
| 适配器 / 桥接 → 小工具 | `02 <长度> <ID> <数据8> <校验> <状态>` |
| 小工具 → 适配器 / 桥接 | `02 <校验方式> <长度> <ID> <数据8> <校验>` |

小工具实际发出的样本（ID 0x24，8 字节，增强校验）：

```
02 02 08 24 22 00 22 00 00 00 00 00 57
|  |  |  |  └────── 8 字节数据 ──────┘ └ 校验
|  |  |  └ ID = 0x24
|  |  └ 长度 = 8
|  └ 校验方式 = 2（增强）
└ 记录类型 0x02 = LIN 数据
```

验算：`pid(0x24) = 0x64`，增强校验 `~(0x22 + 0x22 + 0x64) = 0x57`，与记录一致。

`protocol.parse_frame()` 现在会把两种布局都按校验和打分，取校验通过的那一种，
所以即使以后小工具换回其它顺序也不会静默错位。

另外，小工具连接时会一次性下发一批 `03 02 00 <id>` 记录（帧表下发），
**不是**请求发送帧头。旧实现会把它们当成 ID 0 的帧头请求，主模式下会往总线发垃圾帧，
现在按"帧表项"忽略。

### 6.5 从写（从机应答）表的下发格式

抓包确认：小工具每次**添加 / 修改 / 删除**从写，都会先发一条 6 字节的"表开始"记录，
随后跟上表里所有条目；**删除时后面没有条目**。

```
04 02 03 <b3> <b4> <b5>          6 字节   表开始（后面跟 N 条 04 02 00 记录）
04 02 00 <en> <len> <id> <data8> <crc> <st>   16 字节  一条从写
```

实测抓到的序列（ID 0x30）：

```
04 02 03 32 00 32 | 04 02 00 01 02 30 11 22 00 00 00 00 00 00 DB 02   ← 添加
04 02 03 33 00 33 | 04 02 00 01 02 30 33 44 00 00 00 00 00 00 97 02   ← 改数据
04 02 03 78 39 C9                                                       ← 删除（无条目）
```

所以桥接的做法是：收到 `04 02 03` 就开一个暂存表，等 250 ms 没有新条目后
**整体同步**——表里没有的 ID 关掉应答，表里有的按新数据发布。这样"改数据"和"清除"都能生效。

旧实现把 6 字节的表开始当成 16 字节的从写记录（于是读出 `len=0` 当成"清除"），
后面的真条目全被吞掉——这就是"只能应答第一次、改不动、清不掉"的原因。

此外，小工具连接时会先发一大块（约 870 字节）配置数据。它不是记录流，
解析它会永久错位，所以桥接按"读到满缓冲 + 随后线路安静"判定为配置块并整块跳过。

### 6.6 校验和：原样转发设备的值（实测）

对比同一帧在两台设备上的显示：

| 来源 | 上报 | 校验和 | 小工具判定 |
|---|---|---|---|
| 真实适配器 | `37 22 00 00 00 00 ff 00` | `0x8C` | 02 增强校验成功 |
| 桥接（曾重算） | `37 22 00 00 00 00 ff 00` | `0x8D` | FF 校验失败 |

`0x8C` 是按 **6 字节**（`37 22 00 00 00 00`）算的，`0x8D` 是按 8 字节算的。
多出来的 `ff 00` 是 U200 缓冲区里的残留字节（它每帧都报 `dataLen = 8`）。

**小工具是按它在帧表里给该 ID 配置的长度去校验的**，不是按记录里的长度。
所以桥接现在**原样转发**设备报的数据和校验和（真实适配器就是这么做的），
只有在设备报的校验和为 `0`（不支持）时才按 GUI 的 `Checksum` 设置重算，
并在统计栏记一次 `校验重算 N`。

### 6.7 Header（帧头）记录的真实格式

实测对照（一次发 8 种写法，看小工具认哪种）：

| 发送内容 | 小工具显示 |
|---|---|
| `02 00 <id> … 校验 03` | **Header** ✅ |
| `02 00 <id> … 校验 04` | **Break** ✅ |
| `02 00 <id> … 校验 02` | 接收（空数据）✅ |
| `03 00 <id> … 03` | **完全不显示** ❌ |
| `03 02 00 <id> … 03` | **完全不显示** ❌ |

所以"传输方向"这一列完全由记录的**最后一个字节（状态）**决定：
`01/02` = 接收、`03` = Header、`04` = Break、`FF` = 校验失败。

`03` 开头的记录是小工具**发给**适配器的"请求一个帧头"格式，
适配器**上报**帧头用的是"长度为 0 的数据记录 + 状态 0x03"：

```
02 00 <id> 00 00 00 00 00 00 00 00 <crc> 03     13 字节
```

`crc` 用零长度帧的校验值（`~pid`）。主站呼叫没人应答时，桥接就发这条记录，
小工具就会显示一行 Header。

**每次总线事务只发一条记录**：有应答就发数据记录（接收），没应答才发 Header。
之前在主模式下"我们合成一条 + 设备再报一条"会导致每次呼叫显示两行 Header，
所以现在完全以设备上报为准，不再自己合成。

从机模式下，U200 自己的应答是它自己发的，设备以回显形式上报（可能不带数据），
桥接会用该 ID 已发布的应答数据补上，所以应答在小工具里显示成"接收 + 数据"。
从机模式下的回显不再被丢弃（主模式才丢弃，避免和软件刚发的内容重复）。

---

## 7. 已知限制

- **只翻译 LIN**；小工具的 CAN 选项卡不会工作（CAN 记录会被忽略并记日志）。
- **离线模式/下载到 flash** 没有映射到 U200；需要后续做软件离线回放。
- **从写表**是"整体下发"语义：添加/修改/删除都是新的 6 字节表开始 + 表里剩余条目。
  桥接按 250 ms 静默后整体同步，因此单条删除、清空都能生效。
- **校验和**：优先透传设备报上来的校验值（真实适配器就是这么做的），并用它反推真实数据长度；
  只有当设备报的校验值对不上任何长度时，才按 GUI 的 `Checksum` 设置重算（统计栏会显示 `校验重算 N`）。
- **TX 回声** 默认不转发（避免重复）；可在 GUI 勾选 `Echo TX data frames to app`。
- **时序**：LIN 4800 bps 一帧约 25 ms；小工具设 5 ms 周期物理上不可能，桥接会尽量排队，必要时丢弃并记日志。
- **com0com** 是内核驱动，必须用签名版（unsigned 包在 x64 上会 `0xE000022F`）。
- **端口对**由 `vport_agent` 代理管理，一个会话只弹一次 UAC；停止/关闭/强杀都会自动删除。
- **一条 LIN 总线只能有一个主站**：如果真实适配器（COM10）已经是主站，U200 就该用 slave，
  不要两边都设 master，否则总线上会出现双主站冲突。
- **同一个 ID 只能有一个应答者**：从写发布的 ID 如果总线上已经有节点在应答，
  会出现两个发送方 → 设备报 `stage=4`，总线帧被破坏。这是物理层冲突，不是桥接 bug。

---

## 8. 测试

```powershell
cd C:\Users\yepei\PlatformIO\ZLG_LIN\bridge
python -m unittest discover -s tests -v
```

当前 100 个测试全部通过（协议、PID、校验和、真实长度反推、两种记录布局、从写表下发、
分片解析与重同步、桥接状态机、从写开/关、日志去重、com0com 端口对解析与空闲号选择、
端口分配、提权代理、LIN 通道探测、中英文词表）。

无硬件时检查 SDK：

```powershell
python tools\probe_backend.py
```

应输出“未找到设备”，而不是 DLL 加载失败。

---

## 9. 故障排查

| 现象 | 排查 |
|---|---|
| `ZLG device not found` | USB 是否插好；设备类型是否为 41（USBCANFD-200U）；是否被 ZCANPRO 占用 |
| `ZCAN_InitLIN failed` | 固件是否支持 LIN；是否选对 LIN 通道；是否接好 LIN/GND |
| `ZCAN_StartLIN failed` | 同上；主机模式确认上拉；检查 LIN 总线 |
| 设备管理器里 `USBCANFD-200U` 但不出现在串口列表 | **正常**：200U 是 WinUSB 设备，永远不会有 COM 口，必须走 com0com |
| `com0com setupc install failed` / `0xE000022F` | 装的是 unsigned 包，换 `com0com-3.0.0.0-i386-and-x64-signed.zip` |
| UAC 被拒 → 端口对没建成 | 重新点 Start 再允许一次；或勾 `Keep pair after stop` 减少弹窗 |
| com0com 端口在对话框里看不到 | pyserial 的 SetupAPI 枚举会跳过 com0com（自定义设备类）；桥接已改为读注册表 `SERIALCOMM`，若第三方工具看不到属正常 |
| 小工具连不上 App side port | 端口是否被别的程序占用；端口对是否还在（`python -m zlg_lin_bridge.cli --list-ports`） |
| 小工具能连但无收发 | 看桥接日志是否有 `APP>` 原始字节；确认波特率/主从；确认 U200 通道 |
| 总线有波形但桥接 0 帧 | **先确认线接的是 LIN0 还是 LIN1**：点 `Detect LIN channel` 或 `--detect-channel`，它会报哪一路有帧；只接一路时另一路恒为 0 帧 |
| 两路都选了还是收不到 | 转换器缺独立 12 V（其 12V 脚是输入，U200 的 VBAT 也是输入，互接不供电）；还需共地 |
| 收到帧但校验错 | 小工具的校验模式与总线不一致；桥接的 `Checksum` 设置（本机总线实测为 **enhanced**） |
| **能收不能发** | ①`Mode` 是 slave 时不会主动发帧，只有主站请求对应 ID 才应答；要主动发就切 master ②master 模式需要 1k 上拉（U200 可用内部上拉，日志应出现 `Internal 1k LIN pull-up enabled`）③VBAT 要供 12 V 且共地 ④总线上不能有两个主站 |
| 发出去了但从机不认 | 从写的 ID 或数据长度与主站请求的不一致；LIN 主站请求哪个 ID、多长，从站必须匹配 |
| 日志刷 `stage=4` | 同一 ID 上有两个节点同时应答（例如真实从机 + U200 从写）。去掉其中一个 |
| 日志刷 `stage=6/12` | 主站请求了某个 ID，但总线上没有节点应答。属正常提示，可忽略 |
| 周期发送堆积 | 降低周期频率；LIN 物理帧时间 > 设定周期 |

---

## 10. 代码结构说明

- `protocol.py`：纯字节协议，不依赖 ZLG/串口，方便测试；两种 LIN 数据布局自动判别。
- `vport.py`：com0com 端口对管理；读注册表（无需管理员）发现端口对，建/删时用 `setupc`。
- `vport_agent.py`：一次 UAC 的提权常驻代理，负责建端口、守着 GUI 进程、退出时删端口。
- `zlg_backend.py`：只负责 ZLG；所有调用加锁；64 位指针返回值用 `restype` 修正；
  设备句柄进程内共享（双通道只 `ZCAN_OpenDevice` 一次）；`probe_channels()` 旁听两路做通道探测。
- `bridge.py`：状态机；串口读线程 + ZLG 接收线程；Publish 缓存；日志去重；重启 LIN 后重放。
- `gui.py` / `cli.py`：薄 UI；`zlg_channel=-1` 表示 `auto`，`-2` 表示双通道。
- `tools/converter_sim.py`：不依赖 ZLG，用来抓小工具行为。

### 通道探测的取舍

- **默认手动选通道**，并记住在 `bridge_config.json` 里，参数是确定的；
- `auto` 只在**恰好一路有报文**时采用，不存在歧义；
- 两路都有报文时日志与界面都会提示手动选；
- 需要同时桥接两路，选**双通道**：GUI 会起两个 `Bridge` 实例 + 两对虚拟串口，
  设备句柄在进程内共享，只 `ZCAN_OpenDevice` 一次。

---

## 11. 下一步

1. 用真实车/台架确认从写用到的 ID 集合，避免与总线上已有节点抢答（`stage=4`）。
2. 需要 U200 主动发帧时，把 `Mode` 切到 master（同一总线上只能有一个主站）。
3. 长跑测试：周期发送 + 线程稳定性 + 端口对反复建删。
