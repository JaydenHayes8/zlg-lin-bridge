# ZLG USBCANFD-200U → CAN_LIN_Tool LIN 桥接

[![tests](https://github.com/JaydenHayes8/zlg-lin-bridge/actions/workflows/tests.yml/badge.svg)](https://github.com/JaydenHayes8/zlg-lin-bridge/actions/workflows/tests.yml)
[![license: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![platform](https://img.shields.io/badge/platform-Windows%2010%2F11%20x64-lightgrey)
![python](https://img.shields.io/badge/python-3.10%2B%20(64bit)-blue)

> 关键词：CAN_LIN_Tool V6.0 · 周立功 USBCANFD-200U · LIN 桥接 · 虚拟串口 · com0com ·
> ZLG zlgcan · 从写应答 · LIN Header · 串口协议逆向

让只支持串口的 **CAN_LIN_Tool V6.0** 上位机，用上周立功 **USBCANFD-200U** 这个
USB 隔离 LIN 硬件，不需要修改上位机。

```
CAN_LIN_Tool V6.0 ──COM40──[com0com 虚拟串口对]──COM41── 本桥接 ──ZLG SDK── USBCANFD-200U ── LIN 总线
```

核心是把上位机与它自家转换器之间的**串口协议逆向出来**，再用 ZLG SDK 翻译成 LIN 操作。
协议细节见 [`notes/参考报文_关键对比.md`](notes/参考报文_关键对比.md) 和
[`notes/开发日志_2026-12-07.md`](notes/开发日志_2026-12-07.md)。

## 功能

- **主站 / 从站**两种模式，支持从写（从机应答）
- **双通道**：LIN0 + LIN1 可同时运行（两组虚拟串口，设备句柄共享）
- **端口像真设备一样插拔**：启动出现、停止/关窗/**进程被强杀**都会自动消失（提权代理实现，一次 UAC）
- 通道号固定：LIN0 → `COM40/41`、LIN1 → `COM42/43`，被占用自动顺延到下一个空闲偶数对
- 中英文界面可切换（运行中也能切）
- 校验和、PID、Header/Break 状态按实测协议处理，和真实适配器逐字节一致

## 快速开始

```powershell
# 1) 环境检测 / 一键安装（推荐）
setup_env.bat

# 2) 或手动
pip install -r bridge/requirements.txt
# 装 com0com 签名版（vendor/com0com/），装 ZLG USB 驱动
python -m zlg_lin_bridge.gui     # 在 bridge 目录下运行
```

界面里选通道和主从 → **启动桥接**（弹一次 UAC 建虚拟串口）→
在 CAN_LIN_Tool 里打开界面显示的**软件侧端口**。

详细步骤见 [`便携说明.md`](便携说明.md)、[`bridge/README.md`](bridge/README.md)。

## 逆向出来的协议（本仓库的重点）

两个方向的 LIN 数据记录**字段顺序不一样**：

| 方向 | 布局 |
|---|---|
| 适配器 → 上位机 | `02 <长度> <ID> <数据8> <校验> <状态>` |
| 上位机 → 适配器 | `02 <状态> <长度> <ID> <数据8> <校验>` |

- "传输方向"列由**最后字节**决定：`01/02`=接收、`03`=Header、`04`=Break、`FF`=校验失败
- Header 上报 = **长度 0 的数据记录 + 状态 0x03**；`03` 开头的记录是上位机自己"请求帧头"的格式
- 从写表下发：`04 02 03 …`（6 字节，表开始）+ 若干 `04 02 00 …`（16 字节条目）；
  **删除 = 一次没有条目的表下发**
- U200 每帧都报 `dataLen=8` 且缓冲区不清零，真实长度要靠校验和反推
- 上位机连接时会先发约 870 字节配置块，不是记录流，需要整块跳过

完整的现象 → 根因 → 修复过程在开发日志里（含实测数据）。

## 目录

```
bridge/                    桥接程序
  zlg_lin_bridge/          protocol / vport / vport_agent / zlg_backend / bridge / gui / cli
  tests/                   108 个单元测试
  tools/                   converter_sim.py（抓上位机行为）、two_channel_test.py（硬件回归）
  README.md                使用与排错手册
tools/setup_env.py         环境检测 / 一键配置
setup_env.bat              双击入口
notes/                     开发日志、参考报文、上位机文档摘录
docs/analysis/             方案分析报告
vendor/                    （不入库）上位机最简运行文件 + com0com 安装包
```

## 测试

```powershell
cd bridge
python -m unittest discover -s tests -v      # 108 项，无需硬件

# 硬件回归：LIN0/LIN1 对接后跑（先停掉 GUI 的桥接）
python tools/two_channel_test.py
```

硬件回归结果：单向 50/50，从写应答 25/25（预热 5 帧），
真实双向 400 轮 `0x24` 400/400、`0x1A` 393/400、0 空帧。

## 运行要求

- Windows 10/11 64 位，Python 3.10+ 64 位
- [pyserial](https://pypi.org/project/pyserial/)
- com0com 签名版（虚拟串口驱动）
- 周立功 ZLG SDK（`zlgcan.py` / `zlgcan.dll` / `kerneldlls`）与 USBCANFD 系列 USB 驱动

**不运行桥接时对原程序没有任何影响**：不生成端口、不占用设备、无后台服务、无开机自启。

## 已知限制

- 只翻译 LIN；上位机的 CAN 选项卡不工作
- 一条 LIN 总线只能有一个主站；同一 ID 只能有一个应答者
- 从机模式下开头几帧没有应答是 LIN 从机的波特率同步过程，属正常现象

## 相关项目

- [luojiaaoo/python-can-zlg](https://github.com/luojiaaoo/python-can-zlg)：同为周立功设备 + Python，
  但那是 **CAN/CAN FD** 的 `python-can` 后端插件；本仓库是 **LIN** 的串口桥接应用，两者互补。
- [USBCANFD-200U 的 LIN 说明](http://www.zlgcan.com/usbcanfd-200u-lin-zlgcan/1435/)
- [com0com](https://github.com/Foadsf/com0com-chocolatey)

## 许可证

MIT，见 [LICENSE](LICENSE)。周立功 SDK、CAN_LIN_Tool、com0com 的版权归各自厂商，
不在本仓库分发。
