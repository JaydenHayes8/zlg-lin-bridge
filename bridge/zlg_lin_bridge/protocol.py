"""Wire protocol of the CAN_LIN_Tool V6.0 USB-CDC adapter.

The adapter exposes a virtual COM port.  The application and the adapter
exchange small, fixed size binary records.  This module implements only the
records needed for LIN; CAN records are recognised so that the stream stays
in sync, but they are not translated.

Records observed in the vendor documentation / captured CSV files / live
traces of ``CAN_LIN_Tool V6.0``:

    LIN data (adapter -> app)
                    02 <len> <id> <data[8]> <checksum> <status>     13 bytes
    LIN data (app -> adapter)
                    02 <status> <len> <id> <data[8]> <checksum>     13 bytes
    LIN header      03 00    <id> <00 * 8>   00        03           13 bytes
    slave write     04 02 00 <en> <len> <id> <data[8]> <crc> <st>   16 bytes
    LIN baud        04 01 <baud:uint32-le>                           6 bytes
    LIN mode        06 03 (master) / 06 04 (slave)                  2 bytes
    save config     03 05                                            2 bytes
    CAN frame       01 ...                                          20 bytes
    CAN baud        03 01 ...                                       11 bytes
    CAN 120 ohm     06 01 (on) / 06 02 (off)                        2 bytes

The two LIN data directions are *not* symmetric: the adapter puts the length
first, the application puts the checksum mode first.  :func:`parse_frame`
therefore scores both layouts against the checksum and picks the one that
validates, which keeps working if a tool build ever changes the order again.

The status byte is 0x01 for a valid classic checksum, 0x02 for a valid
enhanced checksum, 0xFF for a checksum/length error and 0x03 for a header.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Optional


# ---------------------------------------------------------------------------
# Record types / lengths
# ---------------------------------------------------------------------------

CAN_FRAME = 0x01
LIN_DATA = 0x02
LIN_HEADER = 0x03
LIN_SLAVE_WRITE = 0x04
LIN_BAUD = 0x04
LIN_MODE = 0x06
SAVE_CONFIG = 0x03
CAN_TERMINATION = 0x06
CAN_BAUD = 0x03

STATUS_CLASSIC = 0x01
STATUS_ENHANCED = 0x02
STATUS_HEADER = 0x03
STATUS_ERROR = 0xFF

CAN_FRAME_LEN = 20
LIN_FRAME_LEN = 13
LIN_SLAVE_WRITE_LEN = 16
#: ``04 02 03 <b3> <b4> <b5>`` - "the slave-response table starts here".
#: Sent before a table download; with no entries after it the tool has just
#: deleted every slave response.
SLAVE_TABLE_LEN = 6
LIN_BAUD_LEN = 6
CAN_BAUD_LEN = 11


class Kind(str, Enum):
    CAN = "can"
    LIN_DATA = "lin_data"
    LIN_HEADER = "lin_header"
    LIN_SLAVE_WRITE = "lin_slave_write"
    LIN_SLAVE_TABLE = "lin_slave_table"
    LIN_BAUD = "lin_baud"
    LIN_MODE = "lin_mode"
    SAVE = "save"
    CAN_TERMINATION = "can_termination"
    CAN_BAUD = "can_baud"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Frame:
    kind: Kind
    raw: bytes
    id: int = 0
    data: bytes = b""
    checksum: int = 0
    status: int = 0
    enable: bool = False
    baud: int = 0
    master: bool = False
    detail: str = ""

    @property
    def length(self) -> int:
        return len(self.raw)


# ---------------------------------------------------------------------------
# LIN helpers
# ---------------------------------------------------------------------------

def make_pid(frame_id: int) -> int:
    """Return the protected identifier (6 ID bits + 2 parity bits)."""
    frame_id &= 0x3F
    p0 = ((frame_id >> 0) ^ (frame_id >> 1) ^ (frame_id >> 2) ^ (frame_id >> 4)) & 1
    p1 = ((frame_id >> 1) ^ (frame_id >> 3) ^ (frame_id >> 4) ^ (frame_id >> 5)) & 1
    p1 ^= 1
    return frame_id | (p0 << 6) | (p1 << 7)


def id_from_pid(pid: int) -> int:
    return pid & 0x3F


def lin_checksum(pid: int, data: bytes, enhanced: bool = True) -> int:
    """LIN checksum.  Classic covers data only; enhanced covers PID + data."""
    total = sum(data)
    if enhanced:
        total += pid & 0xFF
    return (~total) & 0xFF


def checksum_status(pid: int, data: bytes, checksum: int) -> int:
    """Guess whether a received checksum is classic, enhanced or invalid."""
    if lin_checksum(pid, data, enhanced=False) == (checksum & 0xFF):
        return STATUS_CLASSIC
    if lin_checksum(pid, data, enhanced=True) == (checksum & 0xFF):
        return STATUS_ENHANCED
    return STATUS_ERROR


# ---------------------------------------------------------------------------
# Packing (bridge -> application, and test helpers)
# ---------------------------------------------------------------------------

def pack_lin_data(frame_id: int, data: bytes, checksum: Optional[int] = None,
                  status: int = STATUS_ENHANCED) -> bytes:
    frame_id &= 0x3F
    data = bytes(data[:8])
    if checksum is None:
        checksum = lin_checksum(make_pid(frame_id), data,
                                enhanced=(status != STATUS_CLASSIC))
    return (bytes([LIN_DATA, len(data), frame_id])
            + data.ljust(8, b"\x00")
            + bytes([checksum & 0xFF, status & 0xFF]))


def pack_lin_header(frame_id: int) -> bytes:
    frame_id &= 0x3F
    return (bytes([LIN_HEADER, 0x00, frame_id])
            + b"\x00" * 8
            + bytes([0x00, STATUS_HEADER]))


def pack_slave_write(frame_id: int, data: bytes, enable: bool,
                     checksum: Optional[int] = None,
                     status: int = STATUS_ENHANCED) -> bytes:
    frame_id &= 0x3F
    data = bytes(data[:8])
    if checksum is None:
        checksum = lin_checksum(make_pid(frame_id), data,
                                enhanced=(status != STATUS_CLASSIC))
    return (bytes([LIN_SLAVE_WRITE, 0x02, 0x00, 0x01 if enable else 0x00,
                   len(data), frame_id])
            + data.ljust(8, b"\x00")
            + bytes([checksum & 0xFF, status & 0xFF]))


def pack_slave_table(seed: int = 0) -> bytes:
    """Begin a slave-response table download (``04 02 03``, 6 bytes).

    The tool sends this before every add/change/delete of the 从写 table.  The
    three trailing bytes look like a counter and are ignored by the bridge;
    a download without any entry after it means "delete everything".
    """
    return bytes([LIN_SLAVE_WRITE, 0x02, 0x03,
                  seed & 0xFF, 0x00, seed & 0xFF])


def pack_lin_baud(baud: int) -> bytes:
    return bytes([LIN_BAUD, 0x01]) + int(baud).to_bytes(4, "little")


def pack_lin_mode(master: bool) -> bytes:
    return bytes([LIN_MODE, 0x03 if master else 0x04])


def pack_save() -> bytes:
    return bytes([SAVE_CONFIG, 0x05])


def pack_can_termination(enable: bool) -> bytes:
    return bytes([CAN_TERMINATION, 0x01 if enable else 0x02])


# ---------------------------------------------------------------------------
# Parsing (application -> bridge)
# ---------------------------------------------------------------------------

def _record_length(buf: bytes) -> Optional[int]:
    """Return the record length, 0 for an unknown byte, None if incomplete.

    Every known record is validated as far as possible: a byte that merely
    *looks* like a record type but carries impossible fields (an id above 0x3F,
    a length above 8, ...) is treated as "unknown" so the parser resynchronises
    instead of swallowing the next real record.  The tool sends a large
    configuration blob on connect, and without this the parser stays misaligned
    for the rest of the session.
    """
    if not buf:
        return None
    first = buf[0]
    if first == CAN_FRAME:
        return CAN_FRAME_LEN
    if first == LIN_DATA:
        # A wrong checksum is normal input here (the tool may disagree with the
        # bus about the mode), so the length is trusted without validating it.
        return LIN_FRAME_LEN
    if first == LIN_HEADER:
        if len(buf) < 2:
            return None
        second = buf[1]
        if second == 0x05:          # save (03 05)
            return 2
        if second == 0x01:          # CAN baud (03 01 ...)
            return CAN_BAUD_LEN
        if second in (0x00, 0x02, 0x03):
            return LIN_FRAME_LEN    # LIN header / frame table entries
        return 0
    if first == LIN_SLAVE_WRITE:
        if len(buf) < 3:
            return None
        second = buf[1]
        if second == 0x01:          # LIN baud (04 01 ...)
            return LIN_BAUD_LEN
        if second == 0x02:
            # 04 02 00 ... = one slave-response entry (16 bytes)
            # 04 02 03 ... = "slave-response table follows" (6 bytes)
            # 04 02 02 ... = short control record (6 bytes)
            if buf[2] == 0x00:
                if len(buf) < 6:
                    return None
                if buf[4] > 8 or buf[5] > 0x3F:
                    return 0        # impossible entry: not a real record
                return LIN_SLAVE_WRITE_LEN
            if buf[2] in (0x02, 0x03):
                return SLAVE_TABLE_LEN
            return 0
        return 0                    # unknown sub-type: resync byte by byte
    if first == LIN_MODE:
        if len(buf) < 2:
            return None
        return 2 if buf[1] in (0x01, 0x02, 0x03, 0x04) else 0
    return 0


def _decode_lin_data(raw: bytes) -> dict:
    """Decode a 13 byte LIN data record, whichever direction it came from.

    Two layouts exist in the wild:

    ``A`` (application -> adapter): ``02 status len id data[8] checksum``
    ``B`` (adapter -> application): ``02 len id data[8] checksum status``

    Each candidate is scored by whether its checksum validates; a valid
    enhanced checksum beats a valid classic one, which beats nothing.
    """
    length_a = raw[2]
    data_a = raw[4:4 + min(length_a, 8)]
    id_a = raw[3] & 0x3F
    length_b = raw[1]
    data_b = raw[3:3 + min(length_b, 8)]
    id_b = raw[2] & 0x3F

    def score(pid_id: int, data: bytes, checksum: int, length: int) -> int:
        if length > 8 or len(data) != length:
            return -1
        pid = make_pid(pid_id)
        if lin_checksum(pid, data, enhanced=True) == checksum:
            return 2
        if lin_checksum(pid, data, enhanced=False) == checksum:
            return 1
        return 0

    a = {
        "id": id_a, "data": data_a, "checksum": raw[12],
        "status": raw[1] if raw[1] in (STATUS_CLASSIC, STATUS_ENHANCED) else 0,
        "layout": "A",
    }
    b = {
        "id": id_b, "data": data_b, "checksum": raw[11],
        "status": raw[12], "layout": "B",
    }
    score_a = score(id_a, data_a, raw[12], length_a)
    score_b = score(id_b, data_b, raw[11], length_b)
    if score_a > score_b:
        return a
    if score_b > score_a:
        return b
    # Neither (or both) validated: the application is the one that puts the
    # checksum mode first, which is what we see in live traces.
    return a if raw[1] in (STATUS_CLASSIC, STATUS_ENHANCED) else b


def parse_frame(raw: bytes) -> Frame:
    if not raw:
        return Frame(Kind.UNKNOWN, raw)
    first = raw[0]
    if first == CAN_FRAME:
        return Frame(Kind.CAN, raw, detail="CAN/CANFD frame")
    if first == LIN_DATA and len(raw) >= LIN_FRAME_LEN:
        decoded = _decode_lin_data(raw)
        return Frame(Kind.LIN_DATA, raw, id=decoded["id"],
                     data=bytes(decoded["data"]),
                     checksum=decoded["checksum"], status=decoded["status"],
                     detail=decoded["layout"])
    if first == LIN_HEADER:
        if len(raw) == 2 and raw[1] == 0x05:
            return Frame(Kind.SAVE, raw, detail="save configuration")
        if len(raw) == CAN_BAUD_LEN and raw[1] == 0x01:
            baud = int.from_bytes(raw[2:6], "little")
            return Frame(Kind.CAN_BAUD, raw, baud=baud)
        # Live traces show a one-off burst of ``03 02 00 <id>`` records when
        # the tool downloads its frame table, plus a ``03 03 ...`` setup record.
        # Only ``03 00 <id>`` is a header request; transmitting a header for
        # the table entries would put junk on the bus.
        if raw[1] != 0x00:
            return Frame(Kind.UNKNOWN, raw, detail="frame table entry")
        frame_id = raw[2] & 0x3F if len(raw) >= 3 else 0
        status = raw[12] if len(raw) >= LIN_FRAME_LEN else STATUS_HEADER
        return Frame(Kind.LIN_HEADER, raw, id=frame_id, status=status)
    if first == LIN_SLAVE_WRITE:
        if len(raw) == LIN_BAUD_LEN and raw[1] == 0x01:
            baud = int.from_bytes(raw[2:6], "little")
            return Frame(Kind.LIN_BAUD, raw, baud=baud)
        if len(raw) == SLAVE_TABLE_LEN and raw[1] == 0x02:
            return Frame(Kind.LIN_SLAVE_TABLE, raw,
                         detail=f"slave table, seq {raw[3]:02X} {raw[4]:02X}")
        if len(raw) >= LIN_SLAVE_WRITE_LEN:
            enable = bool(raw[3])
            data_len = min(raw[4], 8)
            frame_id = raw[5] & 0x3F
            if raw[4] > 8 or raw[5] > 0x3F:
                return Frame(Kind.UNKNOWN, raw, detail="bad slave write")
            return Frame(Kind.LIN_SLAVE_WRITE, raw, id=frame_id,
                         data=raw[6:6 + data_len], enable=enable,
                         checksum=raw[14], status=raw[15])
    if first == LIN_MODE:
        second = raw[1] if len(raw) > 1 else 0
        if second in (0x01, 0x02):
            return Frame(Kind.CAN_TERMINATION, raw, enable=(second == 0x01))
        if second in (0x03, 0x04):
            return Frame(Kind.LIN_MODE, raw, master=(second == 0x03))
    return Frame(Kind.UNKNOWN, raw, detail=raw.hex(" "))


class StreamParser:
    """Incremental parser for the adapter's fixed-length record stream."""

    def __init__(self) -> None:
        self._buf = bytearray()
        self.dropped = 0

    @property
    def pending(self) -> bytes:
        return bytes(self._buf)

    def reset(self) -> None:
        self._buf.clear()

    def feed(self, chunk: bytes) -> list[Frame]:
        self._buf.extend(chunk)
        frames: list[Frame] = []
        while self._buf:
            length = _record_length(self._buf)
            if length is None:
                break
            if length == 0:
                # Unknown byte: resynchronise one byte at a time.
                del self._buf[0]
                self.dropped += 1
                continue
            if len(self._buf) < length:
                break
            raw = bytes(self._buf[:length])
            del self._buf[:length]
            frames.append(parse_frame(raw))
        return frames


__all__ = [
    "Kind", "Frame", "StreamParser", "make_pid", "id_from_pid",
    "lin_checksum", "checksum_status", "pack_lin_data", "pack_lin_header",
    "pack_slave_write", "pack_slave_table", "pack_lin_baud", "pack_lin_mode",
    "pack_save", "pack_can_termination", "parse_frame",
    "STATUS_CLASSIC", "STATUS_ENHANCED", "STATUS_HEADER", "STATUS_ERROR",
]
