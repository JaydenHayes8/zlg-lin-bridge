import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from zlg_lin_bridge.zlg_backend import ZlgLinBackend, ZlgError

sdk = Path(r'C:\Users\yepei\PlatformIO\ZLG_LIN\docs\python')
backend = ZlgLinBackend(sdk)
try:
    info = backend.open_device()
    print('FOUND', info.summary())
except ZlgError as exc:
    print('EXPECTED (no hardware):', exc)
