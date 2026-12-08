import requests
from pathlib import Path

url = "https://www.zlg.cn/data/upload/software/Can/USBCANFD-100U_200U_um_V.pdf?1"
out = Path(r"C:\Users\yepei\PlatformIO\ZLG_LIN\docs\manuals\USBCANFD-100U_200U_um_V.pdf")
out.parent.mkdir(parents=True, exist_ok=True)
try:
    r = requests.get(url, timeout=60, verify=False)
    print("status", r.status_code, "len", len(r.content), "type", r.headers.get("content-type"))
    if r.status_code == 200 and r.content[:4] == b"%PDF":
        out.write_bytes(r.content)
        print("saved", out, out.stat().st_size)
    else:
        print(r.text[:500])
except Exception as exc:
    print(type(exc).__name__, exc)
