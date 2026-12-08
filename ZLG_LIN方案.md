# ZLG_LIN 方案日志

- 日期：2026-11-08
- 主题：用 ZLG USBCANFD-200U（V1.05）替代现有非隔离 LIN 调试器，保留 `CAN_LIN_Tool V6.0` 的使用习惯
- 工程根目录：`C:\Users\yepei\PlatformIO\ZLG_LIN`
- 当前状态：方案分析完成；桥接原型完成但**未接真实硬件验证**；U200 不在身边

---

## 1. 背景与目标

现有情况：

- 有一个 ZLG **USBCANFD-200U**，硬件版本 **V1.05**，带 2 路 CANFD + 2 路 LIN。
- ZCANPRO 2.2.5 的 LIN 功能不好用；ZLG 的 ZXDoc 可以开 LIN、功能全，但软件太重、不灵活。
- 另有一个小的 LIN 调试器 `CAN_LIN_Tool V6.0`，软件好用，但配套硬件**没有隔离**。
- 主要目标不是只保护电脑，而是**保护车端**；所以普通 USB 隔离器不够，需要总线侧隔离。
- 希望尽量保留 `CAN_LIN_Tool` 的界面/CSV/周期发送/从机写等使用习惯。

需要决定：

1. 用 ZLG SDK 从零做一个新 LIN 上位机；
2. 仿制 `CAN_LIN_Tool`；
3. 做一个“底层桥接”，让现有 `CAN_LIN_Tool` 直接通过虚拟 COM 口使用 U200；
4. 直接用 ZXDoc；
5. 只加隔离器（已排除为主方案）。

---

## 2. 已阅读/使用的资料

### 2.1 周立功 LIN SDK（四个压缩包）

来源：`D:\BaiduNetdiskDownload\LIN（点进去下载）`

| 压缩包 | 内容 | 用途 |
|---|---|---|
| `lin_c++_251222.zip` | C++ 例程、`zlgcan.h`、`zlgcan.dll`、`kerneldlls` | API 定义最全，含 LIN 调度表、UDS |
| `lin_csharp_250805.zip` | C# 例程、`ZLGAPI.cs` | 参考 LIN 初始化/发送/接收；封装较旧，无调度表 |
| `lin_python_250925.zip` | `zlgcan.py`、`lin.py` | 桥接程序直接使用；含调度表 API |
| `lin_labview_261015.zip` | LabVIEW VI + 运行库 | 未使用 |

要点：

- 这些不是 PDF 手册，是**开发套件（SDK/例程/运行库）**。
- 真正的 API 定义在 `zlgcan.h`；Python 封装在 `zlgcan.py`。
- `zlgcan.dll` + `kerneldlls` 是运行时真正跟硬件通信的库，不能删。
- 已解压到工作区：`docs/python`、`docs/cpp`、`docs/csharp`、`docs/labview`。
- 最新 Python/C++ SDK 包含 `ZCAN_CreateLINSchedule`、`ZCAN_UDS_ControlEX` 等导出；C# 例程较旧。

### 2.2 U200 用户手册（V1.05）

已下载并提取文本：

- PDF：`docs/manuals/USBCANFD-100U_200U_um_V.pdf`
- 文本：`docs/manuals/USBCANFD-100U_200U_um_V.txt`
- 手册版本：`UM01010101 1.07 Data:2025/08/15`
- 在线链接：https://www.zlg.cn/data/upload/software/Can/USBCANFD-100U_200U_um_V.pdf

### 2.3 现有小工具资料

位置：

`D:\BaiduSyncdisk\阀门\协议\软件\LIN转换器资料\can_lin_tool_V6.0\can_lin_tool_v6.0_SDK`

关键文件：

- `01_CAN_LIN_Tool V6.0上位机\can_lin_tool_v6.0\CAN_LIN_Tool_V6.0.exe`
- `参考资料\01_CAN LIN透传介绍\LIN协议结构体.txt`
- `参考资料\01_CAN LIN透传介绍\LIN通讯13字节串口协议介绍.jpg`
- `参考资料\01_CAN LIN透传介绍\串口开发配置LIN波特率配置指令.txt`
- CSV 样例：`lin_test_data_*.csv`

从二进制和资料确认：

- 小工具是 **Qt5 + QSerialPort**，通过 USB CDC 虚拟串口通信。
- 没有发现它按 USB VID/PID 绑定；理论上只依赖 COM 口，但**尚未实测**。
- 它的协议是固定长度、可解析的。

---

## 3. 关键结论（先看这段）

1. **不建议一上来从零写完整上位机**：工作量大，且 ZXDoc 已覆盖 LDF/调度等高级功能。
2. **虚拟串口协议桥是当前最划算的路线**：复用现有小工具，1～2 周可出可用版。
3. **C# 可以用于仿制/新工具，但不是必须**；C++ 不会让 LIN 更快，LIN 瓶颈在总线和驱动。
4. **原生仿制理论上少一层、长期可更稳，但不是“一定更稳”**；新代码早期 bug 更多。
5. **U200 的总线侧隔离适合保护车端**；普通 USB 隔离器只保护电脑，不保护车。
6. **U200 V1.05 内置 12V 和内置软件使能上拉**；之前按 2022 年文章写的“必须外接 1 kΩ / 必须外接 VBAT”不适用于 V1.05。
7. **小工具的“12V 使能”不能直接驱动 U200**：手册/SDK 没有公开的 12V 软件开关；需要外加继电器/程控电源。
8. **当前桥接只支持一个进程一个 LIN 通道**；两个 LIN 通道同时用需要扩展成双通道版本。

---

## 4. U200 V1.05 硬件事实（按手册修正）

### 4.1 LIN 接口

- 200U 有 **2 路 LIN**：LIN0、LIN1。
- LIN 是独立 4P：**GND、VBAT、LIN0、LIN1**（以手册表 2.1 和连接器丝印为准），不是 DB9 的 CAN 引脚。
- 默认硬件配置为**从模式**；配置为主模式时需要上拉，V1.05 用内部软件使能电阻。

### 4.2 内置 12V

- **200U V1.05 内置 12V 供电**（100U 是 V1.04 起支持）。
- 使用内置 12V 时：**接 LIN0/LIN1 + GND，不接 VBAT**。
- 如果 VBAT 有外部电源接入，LIN 供电会**自动切到 VBAT**。
- 内置 12V 适合少量从站（手册建议不超过 5 个），**不是大功率程控电源**，不适合给整车 ECU 大电流供电。

### 4.3 内置上拉

- **V1.05 内置软件使能的上拉电阻**，主机模式**无需外接 1 kΩ**。
- 只有 **USBCANFD-200U V1.03、100U V1.02** 及更早版本才需要外接 1 kΩ（串二极管）到 VBAT。
- 桥接程序在 master 时会写 `0/lin_initenal_resistance = 1`，对应打开内部电阻；slave 写 `0`。

### 4.4 隔离

- 手册：CAN 和 LIN 通道有**独立电气隔离**，隔离耐压 **2500 VDC**。
- 这是 **USB/PC 侧 ↔ 总线侧** 的隔离，能同时保护电脑和车端。
- 注意：隔离不等于车规级抛负载/浪涌保护；车端严苛瞬态仍需外加 TVS/保护。

### 4.5 12V 使能（重要）

- 手册只写了“内置 12V 供电 + 外部 VBAT 自动切换”，**没有写软件开关**。
- 当前 SDK、设备 XML 里没有 `12v_enable` 之类的属性。
- 小工具的“12V 使能”命令**没有可映射的 ZLG 属性**；桥接只能记录/忽略。
- 如果必须软件控制 12V 通断，需要外加继电器/程控电源/USB 继电器。
- 如果 ZXDoc 里也有“使能”勾选，需要确认它指的是 **LIN 通道使能** 还是 **12V 输出使能**：
  - LIN 通道使能：桥接可以做；
  - 12V 输出通断：手册未公开，需要抓 ZXDoc 的 `ZCAN_SetValue` 调用才能确认。

### 4.6 固件

- LIN 功能需要支持 LIN 的固件。
- 手册对应 V1.05 硬件；2022 年文章示例是 200U V2.14 / 硬件版本 3。
- **不要跨硬件版本乱刷**；先确认设备信息，再决定是否升级。

---

## 5. 现有小工具 `CAN_LIN_Tool V6.0` 分析

### 5.1 它是什么

- Qt5 + `QSerialPort` 程序。
- 通过 USB CDC 虚拟串口和配套调试器通信。
- 不加载 `zlgcan.dll`，也不依赖厂商 USB 驱动 DLL。
- 功能：手动发送、周期发送、CSV 列表发送、从机响应、64 个 ID 过滤、波特率配置、离线模式、节点检查、12V 使能。

### 5.2 串口协议（已文档化部分）

LIN 数据帧（13 字节）：

```text
02 <len> <id> <data[8]> <crc> <status>
```

- `len`：数据长度 0～8
- `id`：0～63（不是 PID）
- `crc`：校验和
- `status`：`0x01` 经典校验成功、`0x02` 增强校验成功、`0xFF` 校验失败、`0x03` Header

LIN Header（推断 13 字节）：

```text
03 00 <id> <00 × 8> 00 03
```

> 首字节 0x03 是从 CSV 的 `03帧Header` 推断；也可能是 `02 ... status=03`。桥接解析两种都支持，发送用 0x03，待抓包确认。

从机写（16 字节）：

```text
04 02 00 <enable> <len> <id> <data[8]> <crc> <status>
```

LIN 波特率（6 字节）：

```text
04 01 <baud:uint32-le>
```

例如 4800：`04 01 C0 12 00 00`

主/从模式（2 字节）：

```text
06 03  # master
06 04  # slave
```

保存配置（2 字节）：

```text
03 05
```

CAN 帧（20 字节）和 CAN 波特率（11 字节）也存在，但桥接目前不翻译 CAN。

### 5.3 未确认点

- 小工具连接时是否有未文档化握手/版本读取命令。
- Header 首字节到底是 0x03 还是 0x02 + status=0x03。
- 从机写实际长度是 16 还是 15 字节（文档结构体是 16）。
- 小工具是否按 COM 描述/VID/PID 过滤端口。
- 12V 使能命令的具体字节。

这些需要用小工具 + `converter_sim.py` 抓一次串口确认。

---

## 6. 方案对比

| 方案 | 做法 | 优点 | 缺点/工作量 |
|---|---|---|---|
| A. 新做 LIN 上位机 | C#/Python/Qt + ZLG SDK | 完全可控，可做 LDF/调度/CAN/诊断 | MVP 4～6 周，稳定版 2～3 个月 |
| B. 仿制小工具 | C# + ZLG SDK，做类似 UI/功能 | 比 A 小，界面可按习惯 | MVP 1～2 周，完整 3～6 周；12V/离线仍受 U200 限制 |
| C. 虚拟串口桥 | com0com + 协议翻译 + ZLG SDK | 复用现有小工具，1～2 周；改动最小 | 多 com0com/握手两个风险点；只 LIN；12V 不能映射 |
| D. ZXDoc | 直接用 ZLG 软件 | 零开发，支持 LIN/LDF/Python | 软件重、不灵活；授权/版本；LDF 调度需实测 |
| E. 只加隔离 | USB 隔离器/隔离版调试器 | 最快最便宜 | **USB 隔离器只保护 PC，不保护车端**；不解决 ZCANPRO 不好用 |

### 6.1 语言/性能

- **C# + WinForms/WPF**：Windows 桌面工具首选，开发快；CSV、表格、串口都方便。
- **C++ + Qt**：适合跨平台/已有 Qt 团队/大量高速 CANFD；**对 LIN 没有性能优势**。
- **Python + PySide6/Tkinter**：原型最快；打包/长期产品不如 C#。
- C# 和 C++ 都调用同一个 `zlgcan.dll`；LIN 最高 20 kbps，语言开销可忽略。
- 精确调度应使用 ZLG **硬件调度表**，不要依赖软件定时器。

### 6.2 仿制 vs 桥接稳定性

| | 桥接 | 原生仿制 |
|---|---|---|
| 层次 | App → com0com → Python → DLL → U200 | 新 App → DLL → U200 |
| 故障点 | 多虚拟串口 + 协议翻译 | 少一层，但新代码 bug 多 |
| 复用 | 复用小工具 UI/CSV/周期发送 | 全部重写 |
| 时序 | 受 App 定时器 + 串口延迟影响 | 可用硬件调度表，时序更好 |
| 长期 | 依赖小工具 + com0com | 自主可控 |
| 早期稳定性 | 较高（小工具成熟） | 较低（新代码） |

结论：桥接的稳定性瓶颈通常不是协议翻译，而是 **com0com 驱动** 和 **小工具的未文档化握手**；解决后可长期运行。原生仿制少一层，长期可更稳，但需要完整测试。

---

## 7. 桥接原型（已实现）

### 7.1 架构

```text
CAN_LIN_Tool V6.0（COM10）
        │
   com0com 虚拟串口对  COM10 <-> COM11
        │
Python 桥接（COM11）
  ├─ 解析 13/16/6/2 字节协议
  ├─ PID 奇偶校验、校验和、流式分片
  ├─ 翻译成 ZLG LIN API
  └─ 把 ZLG 收到的帧打包回 13 字节
        │
   zlgcan.dll → USBCANFD-200U → LIN 总线
```

### 7.2 代码位置

```text
C:\Users\yepei\PlatformIO\ZLG_LIN\
  bridge\
    README.md
    requirements.txt
    run_gui.bat
    run_cli.bat
    run_simulator.bat
    zlg_lin_bridge\
      __init__.py
      __main__.py
      protocol.py       # 协议编解码、PID、校验和
      zlg_backend.py    # zlgcan.dll 的 LIN 封装
      bridge.py         # 串口 <-> ZLG 状态机
      gui.py            # Tkinter 界面
      cli.py            # 命令行
    tools\
      converter_sim.py  # 模拟小工具调试器，抓 App 串口行为
      probe_backend.py  # 无硬件时检查 SDK 加载
    tests\
      test_protocol.py
      test_bridge.py
  dist\
    ZLG_LIN_bridge_prototype.zip
```

### 7.3 已验证

- 26 个单元测试全部通过（协议、PID、校验和、分片解析、桥接状态机）。
- ZLG Python SDK 能加载；`zlgcan.dll` 的 LIN/调度/UDS 导出存在。
- 无设备时 `ZCAN_OpenDevice(41,...)` 正确返回“未找到设备”，不崩溃。
- 协议编解码与厂商 CSV 的 PID/校验和样例一致（ID 0x1A、0x24、0x1F 等）。
- Python 3.14.3 + pyserial 3.5 可用。

### 7.4 未验证

- 真实 U200 上 `SetLINPublish + TransmitLIN` 的时序。
- 小工具连接时的完整握手/未知帧。
- com0com 在 Windows 11 上的安装/签名。
- 从机模式、Header、错误帧在小工具里的显示。
- 双 LIN 通道同时使用。
- 12V 使能命令的实际字节和映射。

### 7.5 已实现的功能

- 主/从模式、波特率、经典/增强校验。
- 发 Header、发完整帧（Publish + Header）。
- 从机响应（Publish/Subscribe）。
- 接收数据帧、错误帧、事件。
- 重启 LIN 后重放 Publish 配置。
- TX 回声可配置（默认关闭，避免重复显示）。
- GUI/CLI/模拟器。
- 配置保存到 `bridge/bridge_config.json`。

### 7.6 已知限制

- **一个进程一个 LIN 通道**；两个通道同时用需要双通道版本。
- **只翻译 LIN**；小工具 CAN 选项卡无效。
- **离线模式/下载到 flash** 没有映射到 U200。
- **12V 使能**不能映射；需要外部继电器/程控电源。
- Header 首字节、从机写长度、握手待抓包确认。
- 当前桥接不会自动重连；拔插 U200 后要 Stop/Start。

---

## 8. 使用与退出（已确认的结论）

### 8.1 会不会一直占用设备

- 桥接运行期间会持有 U200 设备句柄，并占用桥接侧 COM 口（如 COM11）。
- 这期间 **ZCANPRO/ZXDoc 不能再打开同一个 U200**。
- 小工具占用另一个虚拟 COM 口（COM10），不直接占用 U200。
- 退出后句柄和 COM 口释放，其他软件可以重新打开。

### 8.2 怎么退出

| 方式 | 结果 |
|---|---|
| GUI 右上角 X | 调用 `_stop`，ResetLIN + CloseDevice + 关串口，然后退出 |
| Stop bridge | 只停桥接，GUI 保留，可再 Start |
| CLI Ctrl+C | 调用 `bridge.stop()`，正常释放 |
| 任务管理器结束 python.exe | 进程退出，Windows 释放句柄/COM |
| 直接拔 U200 | **不会退出 Python 进程**；桥接报设备错误，小工具断连；重插后要 Stop/Start |

**不要用拔设备当退出方式。** 正常退出用 Stop/关闭 GUI。

### 8.3 使用顺序

1. 启动桥接，选 COM11，选 LIN0，Start。
2. 打开 `CAN_LIN_Tool`，选 COM10，连接。
3. 小工具设置波特率/主从/校验；桥接负责配置 U200。
4. 不用时：小工具断开/关闭 → 桥接 Stop → 关 GUI。

### 8.4 两个 LIN 通道

当前原型：

- 一次只能用一个 LIN 通道；换通道要在 GUI 里 Stop → 改 channel → Start。
- 不能直接开两个桥接进程去打开同一个 U200（可能冲突，未验证）。

目标双通道：

```text
小工具窗口 #1（COM10）── com0com 对1 ── 桥接通道1 ── U200 LIN0
小工具窗口 #2（COM12）── com0com 对2 ── 桥接通道2 ── U200 LIN1
```

需要把桥接扩展成“一个进程、一个 U200、两个 LIN 通道、两个虚拟 COM 口”，约 1～2 天工作量；尚未实现。

---

## 9. 风险与待确认

| 风险/问题 | 影响 | 应对 |
|---|---|---|
| U200 固件不支持 LIN | 无法初始化 | 先跑 `docs/python/lin.py` 自测；按正确硬件版本升级 |
| 小工具连接握手未文档化 | 桥接连不上/控件不刷新 | 用 `converter_sim.py` 抓包，补握手 |
| com0com Windows 11 签名/安装 | 虚拟串口不可用 | 用签名版；或商业虚拟串口 |
| com0com 端口不被小工具列出 | 无法选择 | 刷新/换虚拟串口驱动；确认是否按描述过滤 |
| 12V 使能无法映射 | 小工具 12V 勾选无效 | 外加继电器/程控电源；或确认 U200 内置 12V 自动方案是否够用 |
| 内置 12V 电流有限 | 不能给整车 ECU 大电流供电 | 用外部 VBAT/车端电源；U200 只做 LIN |
| 双通道未实现 | 不能同时开两个小工具窗口 | 扩展双通道桥接 |
| 离线模式无法映射 | “下载到 flash”失效 | 保留原硬件做离线，或做软件离线回放 |
| 只支持 LIN | CAN 选项卡无效 | 需要 CAN 时扩展 20 字节协议到 ZLG CAN API |
| 12V/离线/节点检查是硬件相关 | 仿制也未必能完全替代 | 先确认这些功能是否必须 |

### 需要用户确认

1. 小工具的 **12V 使能**是必须用的功能吗？是给 DUT 供电，还是只给 LIN 总线上拉？
2. 是否需要 **两个 LIN 通道同时用**？
3. 是否需要 **CAN** 也一起用？
4. U200 的固件版本是多少？能否先用 `lin.py` 自测通过？
5. 小工具连接时有没有特殊现象（必须选特定 COM/驱动）？

---

## 10. 下一步计划

### 10.1 U200 到手后

- [ ] 确认型号 USBCANFD-200U（设备类型 41）、硬件版本 V1.05、固件版本。
- [ ] 按 V1.05 手册接线：LIN0/LIN1 + GND，使用内置 12V 时不接 VBAT；外部 12V 时 VBAT 接 12V，自动切换。
- [ ] 主机模式确认内部软件使能上拉（桥接写 `lin_initenal_resistance=1`），不需要外接 1 kΩ。
- [ ] 运行 `docs/python/lin.py`，做 LIN0↔LIN1 自测。
- [ ] 用示波器/第二节点确认波形、PID、校验和。

### 10.2 抓小工具串口行为（不需要 U200）

- [ ] 安装 com0com，建 `COM10 <-> COM11`。
- [ ] 运行：`python tools\converter_sim.py --port COM11 --record capture.hex`
- [ ] 小工具选 COM10，点连接，切 LIN，设置波特率。
- [ ] 保存 `capture.hex`/终端输出，确认握手、Header、从机写、12V 命令。
- [ ] 把结果补进桥接的未知帧处理。

### 10.3 桥接实测

- [ ] 启动 `run_gui.bat`，选 COM11、LIN0、19200、master。
- [ ] 小工具选 COM10，连接，发单帧。
- [ ] 测试 Header、从机写、周期发送、CSV 列表。
- [ ] 测试经典/增强校验、4800/9600/19200。
- [ ] 测试拔插 USB、关闭/重开 App、桥接重连。
- [ ] 8 小时长跑。

### 10.4 决策

- 如果桥接满足：保留桥接；12V 通断用外部继电器；需要双通道时再扩展。
- 如果需要 LDF/调度/诊断/CAN/长期产品化：再做 C# 新工具；C# 足够，不需要 C++。
- ZXDoc 可作为一次硬件验证/对照，不作为日常轻量工具。

---

## 11. 换电脑后如何继续

1. 拷贝整个工程目录 `ZLG_LIN`，保持 `docs/python` 相对路径。
2. 安装 Python 3.10+，执行 `python -m pip install pyserial`。
3. 新电脑需要重新安装 com0com 并建虚拟串口对（驱动不随工程拷贝）。
4. 确认 `docs/python/zlgcan.py`、`zlgcan.dll`、`kerneldlls` 存在。
5. 跑测试：

```powershell
cd C:\Users\yepei\PlatformIO\ZLG_LIN\bridge
python -m unittest discover -s tests -v
```

6. 启动 GUI：

```powershell
python -m zlg_lin_bridge.gui
```

或双击 `run_gui.bat`。

7. 如果工程路径变了，在 GUI 的 `ZLG SDK directory` 里重新选 `docs\python`。

---

## 12. 关键文件索引

| 文件 | 说明 |
|---|---|
| `ZLG_LIN方案.md` | 本日志 |
| `docs/analysis/ZLG_LIN_方案分析.md` | 完整方案分析报告 |
| `docs/manuals/USBCANFD-100U_200U_um_V.pdf` | U200 用户手册 |
| `docs/python/` | ZLG Python SDK（桥接运行时） |
| `docs/cpp/LIN/zlgcan.h` | ZLG C++ API 头文件 |
| `bridge/README.md` | 桥接使用说明 |
| `bridge/zlg_lin_bridge/protocol.py` | 小工具串口协议编解码 |
| `bridge/zlg_lin_bridge/zlg_backend.py` | ZLG LIN API 封装 |
| `bridge/zlg_lin_bridge/bridge.py` | 桥接状态机 |
| `bridge/tools/converter_sim.py` | 抓小工具串口行为的模拟器 |
| `dist/ZLG_LIN_bridge_prototype.zip` | 桥接打包 |

---

## 13. 参考链接

- [USBCANFD-100U/200U 用户手册（V1.05）](https://www.zlg.cn/data/upload/software/Can/USBCANFD-100U_200U_um_V.pdf)
- [USBCANFD-200U 如何使用 LIN 功能](http://www.zlgcan.com/usbcanfd-200u-lin-zlgcan/1435/)
- [USBCANFD 系列参数（2500 VDC 隔离）](https://www.zlg.com/can/can/canshu/id/223.html)
- [ZXDoc 产品页（LIN/LDF/Python）](https://www.zlg.cn/carbustools/carbustools/product/id/382.html)
- [com0com 签名安装包](https://github.com/Foadsf/com0com-chocolatey)

---

## 14. 一句话总结

**当前方案：先做“虚拟串口协议桥”，让现有 `CAN_LIN_Tool` 通过 com0com 使用 U200 的隔离 LIN；U200 V1.05 用内置 12V + 内置软件上拉，12V 通断需外加继电器；双 LIN 通道和 LDF/调度等需求，等桥接验证后再决定是否扩展或做 C# 新工具。**
