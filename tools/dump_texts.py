from pathlib import Path

root = Path(r'D:\BaiduSyncdisk\阀门\协议\软件\LIN转换器资料\can_lin_tool_V6.0\can_lin_tool_v6.0_SDK')
files = [
    root / '使用说明.txt',
    root / '01_CAN_LIN_Tool V6.0上位机' / '01_CAN通讯测试步骤.txt',
    root / '01_CAN_LIN_Tool V6.0上位机' / '02_LIN通讯测试步骤.txt',
    root / '01_CAN_LIN_Tool V6.0上位机' / '03_CAN_LIN发送多帧报文的方法.txt',
    root / '01_CAN_LIN_Tool V6.0上位机' / '04_LIN学习资料.txt',
    root / '01_CAN_LIN_Tool V6.0上位机' / '参考资料' / 'CAN_LIN_TOOL更新记录.txt',
    root / '01_CAN_LIN_Tool V6.0上位机' / '参考资料' / '01_CAN LIN透传介绍' / 'LIN协议结构体.txt',
    root / '01_CAN_LIN_Tool V6.0上位机' / '参考资料' / '01_CAN LIN透传介绍' / 'CAN小端存储字节排序注意事项.txt',
    root / '01_CAN_LIN_Tool V6.0上位机' / '参考资料' / '01_CAN LIN透传介绍' / '串口开发配置LIN波特率配置指令.txt',
    root / '01_CAN_LIN_Tool V6.0上位机' / '参考资料' / '01_CAN LIN透传介绍' / 'CAN_LIN透传二次开发测试介绍.txt',
    root / '01_CAN_LIN_Tool V6.0上位机' / '参考资料' / '01_CAN LIN透传介绍' / '串口开发配置CAN波特率指令汇总.txt',
]
out = Path(r'C:\Users\yepei\PlatformIO\ZLG_LIN\notes\can_lin_tool_docs.md')
out.parent.mkdir(parents=True, exist_ok=True)
parts = []
for f in files:
    parts.append('\n' + '=' * 100)
    parts.append(str(f))
    parts.append('=' * 100)
    if not f.exists():
        parts.append('MISSING')
        continue
    b = f.read_bytes()
    s = None
    for enc in ('utf-8-sig', 'gbk', 'utf-16'):
        try:
            s = b.decode(enc)
            parts.append(f'[encoding] {enc}')
            break
        except Exception:
            pass
    if s is None:
        s = b.decode('utf-8', errors='replace')
    parts.append(s)
out.write_text('\n'.join(parts), encoding='utf-8')
print(out)
