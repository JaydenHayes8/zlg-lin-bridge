# ZLG USBCANFD-200U LIN 方案分析

日期：2026-11-08  
对象：`D:\BaiduNetdiskDownload\LIN（点进去下载）` 中的周立功 LIN SDK，以及本机现有的 `CAN_LIN_Tool V6.0`、`ZCANPRO 2.2.5`、`USBCANFD-200U`（V1.05）。

> 2026-11-08 更新：按用户提供的 USBCANFD-100U/200U 用户手册（V1.05 硬件）修正了内置 12V、内置上拉和隔离说明；此前按 2022 年文章写的“必须外接 1 kΩ / 外接 VBAT”不适用于 V1.05。

---

## 0. 结论先说

| 你的目标 | 最建议的路线 | 预计工作量 | 主要风险 |
|---|---|---|---|
| 只是保护电脑，现有小工具不想换 | 给现有小工具加全速 USB 隔离器 | 0.5 天 | 只隔 PC，不隔车端；隔离器质量/供电 |
| 要保护车端，同时想用现有小工具 | **虚拟串口协议桥 + U200**（U200 是总线侧隔离） | 1～2 周出可用版 | 小工具串口协议有未文档化握手；com0com 驱动安装；12V 使能无法直接映射 |
| 想保留小工具的界面和习惯，用 ZLG U200 | **做虚拟串口协议桥**（本文重点） | 1～2 周出可用版 | 小工具串口协议有未文档化握手；com0com 驱动安装 |
| 需要 LDF、调度表、Python 自动化 | 先评估 ZLG **ZXDoc**；不满足再自研 | 0.5～1 天评估；自研 1～3 个月 | ZXDoc 授权/版本；LDF 调度实际表现 |
| 想做一个完全自主的 LIN 上位机 | 用 ZLG SDK 自研（C#/Python/Qt） | 1～3 个月 | LDF 解析、调度、UI、测试工作量 |

**我的判断：**

1. **不要一上来从零写完整上位机。** 你的需求里“现有小工具好用、只是硬件不隔离”占主导，重写 UI 的收益低、周期长。
2. **虚拟串口协议桥是可行的，而且是最快保留现有软件体验的“底层”方案。** 小工具是 Qt + `QSerialPort`，通过 USB CDC 虚拟串口通信；它的 LIN 13 字节协议已经在厂商资料里给出。桥接程序把 13 字节协议翻译成 ZLG `zlgcan.dll` 的 LIN API，小工具完全不用改。
3. **如果只是保护电脑，USB 隔离器最省事；但你要保护车端，USB 隔离器不够。** USB 隔离器只隔 PC 和小工具，小工具的 LIN 收发器仍然直接连车；U200 的隔离是 **USB/PC 侧 ↔ CAN/LIN 总线侧**，能同时保护两边。这是选 U200 + 桥接/新工具的关键理由。
4. **如果真正缺的是 LDF/调度表/自动化，先看 ZXDoc。** ZLG 现在的 ZXDoc 支持 LIN、LDF、Python 脚本和第三方 API；ZCANPRO 的 LIN 更偏基础收发。ZXDoc 若不满足，再考虑自研。
5. 我已经在 `bridge/` 下搭好了**可运行的桥接原型**（协议编解码、ZLG 后端、Tkinter 界面、模拟器、26 个单元测试）。目前只做了无硬件测试，接 U200 后需要按第 8 节做硬件验证。

---

## 1. 资料里到底有什么

四个压缩包不是 PDF 手册，而是**周立功 LIN 二次开发例程 + 运行库**：

| 压缩包 | 内容 | 价值 |
|---|---|---|
| `lin_c++_251222.zip` | VS C++ 例程、`zlgcan.h`、`zlgcan.dll`、`kerneldlls` | **最完整的 API 头文件**，含 LIN 调度表、UDS、发布/订阅 |
| `lin_csharp_250805.zip` | C# WinForms 例程、`ZLGAPI.cs` | 快速看 LIN 初始化、发送、接收、合并接收 |
| `lin_python_250925.zip` | `zlgcan.py`、`lin.py` | 最适合做原型/自动化；含调度表 API |
| `lin_labview_261015.zip` | LabVIEW VI + 运行库 | 参考价值较低，除非你用 LabVIEW |

关键结论：**周立功的 LIN API 不是“只能发收”，能力比 ZCANPRO 界面暴露出来的多**。`zlgcan.h` 里有：

- `ZCAN_InitLIN` / `ZCAN_StartLIN` / `ZCAN_ResetLIN`
- `ZCAN_SetLINPublish` / `ZCAN_SetLINSubscribe`（主/从响应配置）
- `ZCAN_TransmitLIN`（发 header；配合 Publish 发完整帧）
- `ZCAN_GetLINReceiveNum` / `ZCAN_ReceiveLIN`
- `ZCAN_WakeUpLIN`
- `ZCAN_SetLINSlaveMsg` / `ZCAN_ClearLINSlaveMsg`
- `ZCAN_CreateLINSchedule` / `ZCAN_AddLINSchedule` / `ZCAN_StartLINSchedule` 等**硬件调度表** API
- LIN UDS（`ZLIN_UDS_REQUEST`、`ZCAN_UDS_ControlEX`）

我用最新 Python SDK 的 `zlgcan.dll` 验证过这些导出都存在（包括 `ZCAN_CreateLINSchedule`、`ZCAN_UDS_ControlEX`）。C# 例程里的 `ZLGAPI.cs` 较旧，没有调度表封装；C++/Python 头文件是新的。

> 注意：`ZCANPRO 2.2.5` 自带的 `zlgcan.dll` 是 2023 年的旧版（1.1.0.8），而 SDK 包里的 DLL 是 2025 年的。做新工具/桥接时要用 SDK 包里的 DLL，不要用 ZCANPRO 目录里的旧 DLL。

---

## 2. U200 的 LIN 硬件事实（很重要）

结合周立功官方手册（USBCANFD-100U/200U 用户手册，UM01010101 1.07，2025/08/15）和产品页：

- USBCANFD-200U 有 **2 路 LIN**（LIN0、LIN1），与 2 路 CANFD 分开。
- LIN 接口是单独的 4P：**GND、VBAT、LIN0、LIN1**（以手册表 2.1 和连接器丝印为准），不是 DB9 的 CAN 引脚。
- **V1.05 内置 12V 供电**：使用内置 12V 时，不接 VBAT，接 **LIN0/LIN1 和 GND**；如果 VBAT 有外部电源接入，LIN 供电会**自动切到 VBAT**。内置 12V 适合少量从站（手册建议不超过 5 个），不适合给整车 ECU 大电流供电。
- **V1.05 内置软件使能的上拉电阻**：主机模式无需外接 1 kΩ；只有 **USBCANFD-200U V1.03、100U V1.02** 及更早版本才需要外接 1 kΩ（串二极管）到 VBAT。你的 1.05 版属于“更高版本”，不需要外接。
- **12V 使能**：手册只写了“内置 12V 供电 + 外部 VBAT 自动切换”，**没有写软件开关**；当前 SDK 和设备 XML 里也没有 `12v_enable` 这类属性。小工具的“12V 使能”命令目前**没有可映射的 ZLG 属性**，桥接只能记录/忽略；如果必须通断 12V，需要外加继电器或程控电源。
- U200 的 CAN 和 LIN 通道有**独立电气隔离**，隔离耐压 **2500 VDC**（手册）。它是 **USB/PC 侧 ↔ 总线侧** 的隔离，能同时保护电脑和车端；这比只加 USB 隔离器更符合你的目标。注意“隔离”不等于车规级抛负载/浪涌保护，车端严苛瞬态仍需外加 TVS/保护。
- **LIN 功能需要支持 LIN 的固件**。手册对应 V1.05 硬件；周立功 2022 年文章示例是 200U V2.14 / 硬件版本 3。**先确认你的硬件/固件版本，不要跨硬件版本乱刷。**
- 官方文章还提到：升级固件后用 **ZXDoc** 使用 LIN 功能；这说明 ZLG 自己后来主推 ZXDoc 做 LIN，而不是 ZCANPRO。

官方资料：
- [USBCANFD-100U/200U 用户手册（含 V1.05 内置 12V、内置上拉说明）](https://www.zlg.cn/data/upload/software/Can/USBCANFD-100U_200U_um_V.pdf)
- [USBCANFD-200U 如何使用 LIN 功能](http://www.zlgcan.com/usbcanfd-200u-lin-zlgcan/1435/)
- [USBCANFD 系列产品参数（含 2500 VDC 隔离）](https://www.zlg.com/can/can/canshu/id/223.html)
- [ZXDoc 产品页（支持 LIN/LDF/Python）](https://www.zlg.cn/carbustools/carbustools/product/id/382.html)

### 2.1 先做 U200 自检

在写任何桥接/新工具之前，先用 ZLG 自己的 Python 例程确认 U200 的 LIN 是通的：

1. 接线（V1.05，内置 12V 方案）：GND 接总线地，LIN0/LIN1 接对应总线；**不接 VBAT**，使用内部 12V。若要使用外部 12V，则 VBAT 接 12V，GND 共地，内部会自动切换。
2. 主机模式：V1.05 内置软件使能上拉，无需外接 1 kΩ；老版本才需要外接。
3. 运行 `docs/python/lin.py`（`OpenDevice` 类型 41，LIN0 主、LIN1 从）。
4. 看是否能收到 LIN0 发、LIN1 收的帧。

如果 `ZCAN_InitLIN` 返回 0 或 `ZCAN_StartLIN` 失败，先解决固件/硬件版本，不要继续做上层。

---

## 3. 现有小工具 `CAN_LIN_Tool V6.0` 是什么

从安装目录和二进制可以确认：

- 它是 **Qt5 + `QSerialPort`** 程序，不是加载 `zlgcan.dll`，也不是 USB 驱动厂商 DLL。
- 它通过 **USB CDC 虚拟串口** 和配套调试器通信。
- 它的串口协议在 `参考资料\01_CAN LIN透传介绍` 里有文档：
  - LIN 数据：`02 <len> <id> <data[8]> <crc> <status>`，共 13 字节
  - LIN Header：`03 00 <id> <00×8> 00 03`，共 13 字节（首字节 0x03 是从 CSV 的 `03帧Header` 推断；也可能是 `02 ... status=03`，桥接两种都兼容，待抓包确认）
  - 从机写：`04 02 00 <enable> <len> <id> <data[8]> <crc> <status>`，共 16 字节
  - LIN 波特率：`04 01 <baud:uint32-le>`，6 字节
  - LIN 主/从模式：`06 03`（主）/ `06 04`（从）
  - 保存配置：`03 05`
  - CAN 帧：20 字节；CAN 波特率：11 字节；CAN 120Ω：`06 01/02`
- 它的功能包括：手动发送、周期发送、CSV 列表发送、从机响应、64 个 ID 过滤、波特率配置、离线模式、节点检查、12V 使能等。

关键点：**小工具的串口协议是固定长度、可解析的；从二进制看它用 `QSerialPort` 只依赖一个 COM 口，没有发现按 USB VID/PID 绑定的逻辑（仍需实测确认）。** 这为“虚拟串口桥”提供了基础。

> 风险：小工具在“连接”时可能还有未文档化的握手/版本读取命令。协议文档只写了透传帧，没有写连接握手。需要实际抓一次串口数据确认；桥接原型里已经带了模拟器，可以先抓小工具的行为。

---

## 4. 方案对比

### 方案 A：从零做一个新的 LIN 上位机（用 ZLG SDK）

**做法：** Python/PySide6 或 C#/WPF，直接调用 `zlgcan.dll`。

**能做的功能：**
- LIN 主/从、波特率、经典/增强校验
- 发 header、发完整帧、从机响应
- 硬件调度表（无条件/事件/偶发/诊断帧）
- 接收时间戳、错误帧、唤醒/睡眠事件
- LDF 导入、信号解析、诊断 UDS
- CSV/ASC/BLF 记录、脚本自动化

**优点：** 完全可控、可做 LDF/调度/自动化、双 LIN 通道、长期维护。

**缺点/工作量：**
- UI + LIN 业务 + LDF 解析 + 调度 + 诊断 + 测试，MVP 约 4～6 周，稳定版 2～3 个月。
- LDF 解析和事件触发帧/偶发帧是主要复杂度。
- Windows 定时器不实时，必须尽量用 ZLG 硬件调度表，而不是软件 `QTimer`。

**适合：** 你需要 LDF 驱动的自动化测试、产线工装、长期工具链。

### 方案 B：照着小工具的功能做一个“类似功能”的新工具

**做法：** 只做小工具现有的功能：手动发、周期发、CSV 列表、从机写、过滤、保存。不做 LDF/调度。

**工作量：** 1～2 周 MVP（Python + Tkinter/PySide6），比方案 A 小很多。

**优点：** 功能目标明确，U200 隔离，界面可以按你的习惯做。

**缺点：** 还是在重写 UI；如果只是想要现有界面，方案 C 更快。做出来也只是“另一个小工具”，没有明显超过 ZXDoc。

### 方案 C：虚拟串口协议桥（推荐优先验证）

**做法：**

```
CAN_LIN_Tool V6.0
      │  打开 COM10（虚拟串口一端）
      ▼
com0com 虚拟串口对  COM10 <-> COM11
      │
      ▼
桥接程序（Python/C#）
  ├─ 解析 13/16/6/2 字节协议
  ├─ 翻译成 ZLG LIN API
  └─ 把 ZLG 收到的帧打包回 13 字节
      │
      ▼
zlgcan.dll → USBCANFD-200U → LIN 总线
```

**优点：**
- 小工具完全不用改，界面、CSV、周期发送、从机写都保留。
- 不需要逆向 USB，不需要写驱动；只做协议翻译。
- 工作量最小：协议已文档化，ZLG API 已封装。
- 可以随时切回真实小工具硬件（换 COM 口即可）。
- 出问题容易定位：桥接程序有完整日志。

**缺点/风险：**
- 需要安装 com0com（内核驱动，Windows 11 签名问题）。
- 小工具的连接握手未文档化，需要抓一次。
- 只支持 LIN；CAN 需要额外做（桥接原型目前忽略 CAN）。
- 小工具的“离线模式/下载到 flash”无法直接映射到 U200（U200 没有同样的 flash 离线配置），需要桥接程序自己实现软件离线，或者放弃该功能。
- 时序：LIN 本身慢（4800 bps 一帧约 25 ms），小工具如果设 5 ms 周期，物理上不可能；桥接要限流/丢弃并记录。

**适合：** 你想保留现有软件体验，只想换隔离硬件；这是“底层直接能用现在的软件”的最现实路径。

### 方案 D：直接用 ZLG ZXDoc

**做法：** 安装 ZXDoc，加载 LDF，配置 LIN 主/从、调度、发送、记录。

**优点：** 零开发；官方支持 U200；支持 LDF、Python 脚本、第三方 API；比 ZCANPRO 的 LIN 更完整。

**缺点：** 需要授权/版本确认；LDF 调度在社区有“加载后调度表不好用”的反馈，需要实测；UI 和你的小工具不同。

**建议：** 先花半天试 ZXDoc。如果它能满足 LDF/调度，直接用它，不要开发。

### 方案 E：只解决隔离（不换软件）

**先分清隔离的是哪一侧：**

- **USB 隔离器**：只隔 PC 和小工具；小工具的 LIN 收发器仍然直接连车。它保护电脑，但**不保护车端**。
- **总线侧隔离**：在小工具和 LIN 总线之间加隔离收发器/隔离器，或直接用 U200 这种带隔离 LIN 的硬件。它保护车端，也保护 PC。
- 如果两边都要保护，**U200 的隔离更合适**；USB 隔离器不够。

**做法：**
- 只保护 PC：在 PC 和小工具之间加 **全速 USB 隔离器**（ADuM3160/ADuM4160 类，带隔离 DC-DC，支持 12 Mbps；很多廉价隔离器只支持低速，不能用于 CDC）。
- 保护车端：用 **U200 的隔离 LIN**（桥接或新工具），或在 LIN 总线侧加隔离收发器模块（更麻烦，需要双收发器/隔离电源）。
- 或者买同厂/其他厂的**隔离版 LIN 调试器**。

**优点：** 只保护 PC 时最快、最便宜；软件完全不变。
**缺点：** USB 隔离器不保护车端；总线侧隔离器可能影响 LIN 波形/成本；不解决 ZCANPRO 不好用的问题。
**适合：** 你只需要保护电脑、小工具功能够用。**你的情况是主要保护车端，所以这条只能作为补充，不是主方案。**

---

## 5. 推荐路线

### 第一阶段（0.5～1 天）：确认硬件和需求

1. 确认 U200 具体型号、硬件版本、固件版本；用 `lin.py` 做 LIN0↔LIN1 自测。
2. 确认小工具的痛点：
   - 只是隔离？
   - 还是 ZCANPRO 不能做 LDF/调度/周期列表/从机写？
3. 如果只是保护电脑：USB 隔离器/隔离版调试器，结束；如果要保护车端：不能用普通 USB 隔离器，走 U200 总线侧隔离，或加隔离收发器。
4. 如果需要 LDF/调度：先试 ZXDoc。

### 第二阶段（1～2 周）：如果决定保留小工具，做虚拟串口桥

1. 安装 com0com，建一对 `COM10 <-> COM11`。
2. 用 `bridge/tools/converter_sim.py` 在 COM11 上模拟调试器，CAN_LIN_Tool 开 COM10，点连接，抓它发出的原始字节。
3. 把抓到的握手/配置序列补进桥接程序；确认 13 字节帧类型。
4. 接 U200，跑 `bridge`，先做主站发单帧，再做从机、Header、周期、CSV 列表。
5. 做 8 小时稳定性测试和异常重连。

### 第三阶段（可选，1～3 个月）：如果桥接满足不了，做新工具

- 优先用 Python + PySide6（开发快）或 C#/WPF（Windows 原生）。
- 直接复用 `bridge/zlg_lin_bridge/zlg_backend.py` 的 ZLG 封装。
- 先做“发收 + 从机 + Header + 记录”，再做 LDF/调度。
- 调度尽量用 `ZCAN_CreateLINSchedule` 硬件调度表，不要用软件定时器。

---

## 6. 桥接方案的技术细节

### 6.1 为什么能成立

- 小工具用 `QSerialPort`，只认 COM 口；com0com 创建的虚拟口对它是透明的。
- 小工具的串口协议是固定长度，首字节决定类型；桥接程序可以做流式解析。
- ZLG SDK 的 LIN API 能覆盖小工具的动作：
  - 发 Header → `ZCAN_TransmitLIN`
  - 发完整帧 → `ZCAN_SetLINPublish` + `ZCAN_TransmitLIN`
  - 从机响应 → `ZCAN_SetLINPublish` / `ZCAN_SetLINSubscribe`
  - 收帧 → `ZCAN_ReceiveLIN`
  - 波特率/主从 → `ZCAN_InitLIN` + `ZCAN_StartLIN`
- U200 的 LIN 是隔离的，满足你的硬件要求。

### 6.2 协议映射表

| 小工具串口记录 | 方向 | 桥接动作 |
|---|---|---|
| `06 03` | App→桥 | 记录 master；必要时重启 LIN 为主 |
| `06 04` | App→桥 | 记录 slave；必要时重启 LIN 为从 |
| `04 01 <baud LE32>` | App→桥 | 记录波特率；必要时重启 LIN |
| `02 <len> <id> <data[8]> <crc> <status>` | App→桥 | 主站：`SetLINPublish(id,data,status)` + `TransmitLIN(pid)`；从站：`SetLINPublish` |
| `03 00 <id> <00×8> 00 03` | App→桥 | `TransmitLIN(pid)`，只发 Header |
| `04 02 00 <en> <len> <id> <data[8]> <crc> <status>` | App→桥 | en=1：`SetLINPublish`；en=0：`SetLINSubscribe` |
| `03 05` | App→桥 | 保存配置到桥接程序的 JSON |
| ZLG 收到 LIN 数据 | 桥→App | `02 <len> <id> <data[8]> <crc> <status>` |
| ZLG 收到错误帧 | 桥→App | `02 ... <status=0xFF>` |
| ZLG 收到 Header（主站自己发的） | 桥→App | `03 00 <id> ... 03` 合成 Header 记录 |
| ZLG 事件（唤醒/睡眠） | 桥→App | 记录日志；小工具若无对应帧类型则只记日志 |

### 6.3 关键实现点

- **PID 奇偶校验**：小工具串口里的 `id` 是 0～63 的 ID；ZLG 的 `PID` 字段带 2 位奇偶校验。桥接要自己算 PID（`make_pid`），否则 ID 0x23 这类帧的 PID 会错。
- **校验和**：小工具的 `crc` 字段对主站发送不是必须的（文档说“无需 pid、crc 校验”），ZLG 硬件会自己算。桥接对收到的帧使用 ZLG 的 `chkSum`，不要自己重算覆盖。
- **主站发完整帧**：ZLG 的模型是“先配 Publish，再发 Header”；桥接按这个顺序调用。厂商 C# 例程的 `Send_header_and_resp` 就是这么做的。
- **从机响应**：`SetLINPublish` 开，`SetLINSubscribe` 关；小工具的“从机写”逐 ID 配置，桥接缓存一份，重启 LIN 后重放。
- **波特率/主从切换**：先 `ZCAN_ResetLIN`，再 `ZCAN_InitLIN` + `ZCAN_StartLIN`；重启后重放 Publish。
- **流式解析**：串口一次可能只来半个帧；按首字节定长、缓存、重同步。
- **线程安全**：ZLG API 用一把锁串行化；串口读线程和 ZLG 接收线程分开。
- **TX 回声**：ZLG 可能把主站自己发的帧也上报（`dir=1`）；默认不转发给 App，避免重复显示；可配置打开。

### 6.4 已实现的原型

代码在 `bridge/`：

```
bridge/
  zlg_lin_bridge/
    protocol.py       # 13/16/6/2 字节协议编解码、PID、校验和
    zlg_backend.py    # zlgcan.dll 的 LIN 封装（64 位安全、线程安全）
    bridge.py         # 串口 <-> ZLG 的翻译与状态机
    gui.py            # Tkinter 控制面板
    cli.py            # 命令行版
  tools/
    converter_sim.py  # 模拟小工具调试器，用来抓 App 的串口行为
    probe_backend.py  # 无硬件时检查 SDK 加载
  tests/
    test_protocol.py  # 协议/PID/校验和/分片解析测试
    test_bridge.py    # 桥接状态机测试（FakeSerial + FakeZLG）
```

已验证：

- 26 个单元测试全部通过；
- ZLG Python SDK 能加载，`ZCAN_OpenDevice(41,...)` 在本机无设备时正确报“未找到设备”；
- `zlgcan.dll` 的 LIN/调度/UDS 导出都存在；
- 协议编解码与 CSV 里的 PID/校验和样例一致（ID 0x1A、0x24、0x1F 等）。

**未验证：**

- 真实 U200 的 `SetLINPublish + TransmitLIN` 时序；
- 小工具连接时的完整握手指令；
- com0com 在你这台 Windows 11 上的安装/签名；
- 从机模式、Header、错误帧在小工具里的显示。

这些需要按第 8 节接硬件确认。

---

## 7. 如果走新工具路线，建议的功能边界

不要一上来做“大而全”。建议 MVP：

1. 设备打开/关闭，LIN0/LIN1，主/从，波特率，经典/增强校验。
2. 发送：
   - 单帧（ID + 数据 + 校验方式）
   - 只发 Header
   - 周期发送
3. 接收：
   - 时间戳、ID/PID、方向、数据、校验和、错误帧
   - 暂停/清空/保存 CSV
4. 从机响应表：逐 ID 开关、数据、校验方式。
5. 唤醒/睡眠。
6. 记录/回放（CSV 先做）。

第二阶段再加：

7. LDF 导入：帧、信号、调度表、诊断帧。
8. 硬件调度表：`ZCAN_CreateLINSchedule`，支持无条件/事件/偶发/诊断。
9. 信号解析/曲线。
10. Python 脚本/自动化。

技术选型：

- **Python + PySide6**：开发最快，适合原型和内部工具；打包用 PyInstaller。
- **C# + WPF/WinForms**：Windows 原生、部署简单；但 C# 封装要补调度 API。
- **C++ + Qt**：性能最好，但开发慢；除非你要做产品级工具。

---

## 8. 硬件验证清单

### 8.1 U200 自检

- [ ] 确认型号是 USBCANFD-200U（设备类型 41）。
- [ ] 确认硬件版本/固件版本；LIN 需要支持 LIN 的固件。
- [ ] V1.05：使用内置 12V 时接 LIN0/LIN1 + GND，不接 VBAT；使用外部 12V 时 VBAT 接 12V，内部自动切换。
- [ ] LIN0 与 LIN1 对接做自测。
- [ ] V1.05 主机模式内置软件使能上拉，无需外接 1 kΩ；仅 V1.03/100U V1.02 需要外接。
- [ ] 运行 `docs/python/lin.py`，确认收发正常。

### 8.2 桥接验证

- [ ] 安装 com0com，创建 `COM10 <-> COM11`。
- [ ] `python tools/converter_sim.py --port COM11 --record capture.hex`。
- [ ] CAN_LIN_Tool 打开 COM10，点连接，切换 LIN，设置波特率。
- [ ] 查看 `capture.hex`，确认连接时发了哪些字节（尤其是握手）。
- [ ] 用 `bridge` 替代模拟器，接 U200，先做主站单帧。
- [ ] 用示波器/第二个 LIN 节点确认波形、PID、校验和。
- [ ] 测试从机响应、Header、周期发送、CSV 列表。
- [ ] 测试经典/增强校验、不同波特率（4800/9600/19200）。
- [ ] 测试拔插 USB、关闭/重开 App、桥接重连。
- [ ] 8 小时长跑，观察丢帧/内存/句柄。

### 8.3 通过标准

- 小工具能正常打开虚拟 COM，连接不报错。
- 主站发单帧，总线上能看到正确 PID/数据/校验和。
- 小工具能收到从机响应并正确显示。
- 从机写能控制对应 ID 的响应。
- 周期/CSV 列表不发生明显堆积或错帧。
- 错误帧/校验失败能显示，不崩溃。

---

## 9. 风险与限制

| 风险 | 影响 | 应对 |
|---|---|---|
| U200 固件太老/硬件版本不支持 LIN | 无法初始化 | 先自检；按 ZLG 工具升级正确固件，不跨版本乱刷 |
| 小工具连接握手未文档化 | 桥接连不上/控件不刷新 | 用模拟器抓包；补握手响应 |
| com0com 在 Win11 签名/安装失败 | 虚拟串口不可用 | 用签名版 com0com；或换 HHD/商业虚拟串口；必要时禁用驱动签名（不推荐） |
| com0com 端口不被小工具列出 | 无法选择 | 刷新端口；检查驱动；用商业虚拟串口（可自定义描述） |
| LIN 主机上拉缺失 | 通信不稳定/从机不响应 | V1.05 用内置软件使能电阻；仅 V1.03/100U V1.02 需外接 1 kΩ 到 VBAT |
| 12V 使能无法映射 | 小工具的 12V 勾选不起作用 | U200 内置 12V 是自动/自动切换，无软件开关；需要通断时外加继电器/程控电源 |
| 小工具周期 < LIN 帧时间 | 队列堆积/丢帧 | 桥接限流并记录；把周期设到物理可行值 |
| 只支持 LIN，不支持 CAN | CAN 选项卡无效 | 若需要 CAN，桥接扩展 20 字节协议到 ZLG CAN API |
| 离线模式无法映射 | “下载到 flash”失效 | 桥接做软件离线回放，或保留原硬件做离线 |
| 桥接程序退出/崩溃 | 小工具断连 | 做守护/托盘/自动重启；日志 |

---

## 10. 建议的下一步

1. **先回答三个问题：**
   - 你的痛点到底是“车端隔离”，还是“ZCANPRO 的 LIN 功能不够”？
   - 你需要 LDF/调度表/自动化，还是只要手动发收、周期、从机写？
   - 你的 U200 固件版本是多少？能不能先用 `lin.py` 自测通过？小工具的“12V 使能”是必须用的功能吗？
2. **如果只是保护电脑：** USB 隔离器即可；**如果要保护车端：** USB 隔离器不够，走 U200 的总线侧隔离（桥接或新工具）。
3. **如果需要 LDF/调度：** 先装 ZXDoc 试半天；能接受就用它。
4. **如果想保留小工具：** 按第 8.2 节抓一次串口，把 `capture.hex` 给我，我可以把桥接的握手/未知帧补齐，然后接 U200 做首轮实测。注意：小工具的“12V 使能”目前无法映射到 U200，需要另外加继电器/程控电源。
5. **如果决定自研新工具：** 先做第 7 节的 MVP，别一开始做 LDF；C# 足够，LIN 不需要 C++ 的性能。

---

## 附录 A：关键文件位置

- SDK 解压：`docs/python`、`docs/cpp`、`docs/csharp`、`docs/labview`
- 桥接原型：`bridge/`
- 方案分析：本文件
- 小工具资料：`D:\BaiduSyncdisk\阀门\协议\软件\LIN转换器资料\can_lin_tool_V6.0\can_lin_tool_v6.0_SDK`

## 附录 B：参考链接

- [USBCANFD-100U/200U 用户手册（V1.05 内置 12V/内置上拉）](https://www.zlg.cn/data/upload/software/Can/USBCANFD-100U_200U_um_V.pdf)
- [USBCANFD-200U 如何使用 LIN 功能（ZLG）](http://www.zlgcan.com/usbcanfd-200u-lin-zlgcan/1435/)
- [USBCANFD 系列参数（2500 VDC 隔离）](https://www.zlg.com/can/can/canshu/id/223.html)
- [ZXDoc 产品页（LIN/LDF/Python）](https://www.zlg.cn/carbustools/carbustools/product/id/382.html)
- [com0com 签名安装包（Chocolatey 修改版）](https://github.com/Foadsf/com0com-chocolatey)
- [LIN 调度表周期问题分析（参考）](https://www.cnblogs.com/jiangchang/p/19080788)
