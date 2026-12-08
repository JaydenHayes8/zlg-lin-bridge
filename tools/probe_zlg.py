import os
import sys
from ctypes import *

SDK = str((__import__('pathlib').Path(__file__).resolve().parents[1] / 'docs' / 'python'))
os.chdir(SDK)
sys.path.insert(0, SDK)

from zlgcan import *  # noqa

z = ZCAN()
print('DLL loaded')
for dev_type, name in [(ZCAN_USBCANFD_200U, 'USBCANFD-200U'), (ZCAN_USBCANFD_100U, 'USBCANFD-100U')]:
    h = z.OpenDevice(dev_type, 0, 0)
    print(name, 'handle=', h)
    if h and h != INVALID_DEVICE_HANDLE:
        info = z.GetDeviceInf(h)
        print(info)
        print('online=', z.DeviceOnLine(h))
        z.CloseDevice(h)
