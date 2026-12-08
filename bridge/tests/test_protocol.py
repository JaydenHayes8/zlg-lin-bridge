import unittest

from zlg_lin_bridge.protocol import (
    Kind, StreamParser, make_pid, lin_checksum, checksum_status, parse_frame,
    pack_lin_data, pack_lin_header, pack_slave_write, pack_slave_table,
    pack_lin_baud, pack_lin_mode, pack_save, pack_can_termination,
    STATUS_CLASSIC, STATUS_ENHANCED, STATUS_HEADER, STATUS_ERROR,
)
from zlg_lin_bridge.protocol import _record_length


class PidTests(unittest.TestCase):
    def test_known_pids_from_csv(self):
        self.assertEqual(make_pid(0x1A), 0x1A)
        self.assertEqual(make_pid(0x23), 0xA3)
        self.assertEqual(make_pid(0x0E), 0x8E)
        self.assertEqual(make_pid(0x0F), 0xCF)
        self.assertEqual(make_pid(0x24), 0x64)
        self.assertEqual(make_pid(0x13), 0xD3)

    def test_all_ids_are_six_bits(self):
        for frame_id in range(64):
            self.assertEqual(make_pid(frame_id) & 0x3F, frame_id)
            self.assertGreaterEqual(make_pid(frame_id), frame_id)

    def test_id_round_trip(self):
        for frame_id in range(64):
            self.assertEqual(make_pid(frame_id) & 0x3F, frame_id)


class ChecksumTests(unittest.TestCase):
    def test_enhanced_known_frames(self):
        # Taken from lin_test_data_*.csv
        self.assertEqual(lin_checksum(make_pid(0x1A), bytes.fromhex("22 22")), 0xA1)
        self.assertEqual(lin_checksum(make_pid(0x24), bytes.fromhex("66 00")), 0x35)
        self.assertEqual(
            lin_checksum(make_pid(0x1F), bytes.fromhex("C8 01 00 00 01 00 00 00")),
            0x16,
        )

    def test_classic_checksum(self):
        self.assertEqual(lin_checksum(0x00, bytes.fromhex("22 22"), enhanced=False), 0xBB)

    def test_checksum_status(self):
        data = bytes.fromhex("22 22")
        pid = make_pid(0x1A)
        self.assertEqual(checksum_status(pid, data, lin_checksum(pid, data)), STATUS_ENHANCED)
        self.assertEqual(
            checksum_status(pid, data, lin_checksum(pid, data, enhanced=False)),
            STATUS_CLASSIC,
        )
        self.assertEqual(checksum_status(pid, data, 0x00), STATUS_ERROR)


class PackTests(unittest.TestCase):
    def test_lin_data(self):
        raw = pack_lin_data(0x01, bytes.fromhex("11 22 33 44 55 66 77 88"), 0xD7, 0x02)
        self.assertEqual(len(raw), 13)
        self.assertEqual(raw.hex(" "),
                         "02 08 01 11 22 33 44 55 66 77 88 d7 02")

    def test_lin_data_pads_short_payload(self):
        raw = pack_lin_data(0x01, b"\x11\x22", 0x00, 0x02)
        self.assertEqual(len(raw), 13)
        self.assertEqual(raw[3:11], bytes.fromhex("11 22 00 00 00 00 00 00"))
        self.assertEqual(raw[1], 2)

    def test_header(self):
        raw = pack_lin_header(0x0E)
        self.assertEqual(len(raw), 13)
        self.assertEqual(raw[0], 0x03)
        self.assertEqual(raw[1], 0x00)
        self.assertEqual(raw[2], 0x0E)
        self.assertEqual(raw[12], STATUS_HEADER)

    def test_slave_write(self):
        raw = pack_slave_write(0x10, bytes.fromhex("11 22 33 44 55 66 77 88"), True, 0x00, 0x02)
        self.assertEqual(len(raw), 16)
        self.assertEqual(raw[:6].hex(" "), "04 02 00 01 08 10")
        self.assertEqual(raw[14], 0x00)
        self.assertEqual(raw[15], 0x02)

    def test_config_records(self):
        self.assertEqual(pack_lin_baud(4800).hex(" "), "04 01 c0 12 00 00")
        self.assertEqual(pack_lin_mode(True).hex(" "), "06 03")
        self.assertEqual(pack_lin_mode(False).hex(" "), "06 04")
        self.assertEqual(pack_save().hex(" "), "03 05")
        self.assertEqual(pack_can_termination(True).hex(" "), "06 01")


class ParserTests(unittest.TestCase):
    def test_parse_data(self):
        raw = bytes.fromhex("02 02 23 66 00 00 00 00 00 00 00 f5 02")
        parser = StreamParser()
        frames = parser.feed(raw)
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0].kind, Kind.LIN_DATA)
        self.assertEqual(frames[0].id, 0x23)
        self.assertEqual(frames[0].data, bytes.fromhex("66 00"))
        self.assertEqual(frames[0].checksum, 0xF5)
        self.assertEqual(frames[0].status, 0x02)

    def test_parse_header(self):
        raw = pack_lin_header(0x0E)
        parser = StreamParser()
        frames = parser.feed(raw)
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0].kind, Kind.LIN_HEADER)
        self.assertEqual(frames[0].id, 0x0E)
        self.assertEqual(frames[0].status, STATUS_HEADER)

    def test_parse_slave_write(self):
        raw = pack_slave_write(0x10, bytes.fromhex("11 22"), True, 0x00, 0x02)
        parser = StreamParser()
        frames = parser.feed(raw)
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0].kind, Kind.LIN_SLAVE_WRITE)
        self.assertEqual(frames[0].id, 0x10)
        self.assertTrue(frames[0].enable)
        self.assertEqual(frames[0].data, bytes.fromhex("11 22"))

    def test_parse_config(self):
        parser = StreamParser()
        frames = parser.feed(pack_lin_baud(19200) + pack_lin_mode(True) + pack_save())
        self.assertEqual([f.kind for f in frames],
                         [Kind.LIN_BAUD, Kind.LIN_MODE, Kind.SAVE])
        self.assertEqual(frames[0].baud, 19200)
        self.assertTrue(frames[1].master)

    def test_fragmented_stream(self):
        raw = pack_lin_data(0x01, b"\x11\x22", 0xD7, 0x02) + pack_lin_header(0x02)
        parser = StreamParser()
        out = []
        for i in range(0, len(raw), 3):
            out.extend(parser.feed(raw[i:i + 3]))
        self.assertEqual([f.kind for f in out], [Kind.LIN_DATA, Kind.LIN_HEADER])
        self.assertEqual(parser.pending, b"")

    def test_resync_on_garbage(self):
        parser = StreamParser()
        out = parser.feed(b"\xAA\xBB" + pack_lin_data(0x01, b"", 0x00, 0x02))
        self.assertEqual(len(out), 1)
        self.assertEqual(parser.dropped, 2)

    def test_can_record_is_recognised(self):
        raw = bytes.fromhex("01 23 01 00 00 00 00 00 00 00 00 08 11 22 33 44 55 66 77 88")
        parser = StreamParser()
        frames = parser.feed(raw)
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0].kind, Kind.CAN)
        self.assertEqual(frames[0].length, 20)


class LinDataLayoutTests(unittest.TestCase):
    """The two directions use different field orders - both must decode."""

    #: Real record from CAN_LIN_Tool V6.0 (app -> adapter).
    TOOL_RECORD = bytes.fromhex("02 02 08 24 22 00 22 00 00 00 00 00 57")

    def test_application_layout_status_len_id(self):
        frame = parse_frame(self.TOOL_RECORD)
        self.assertEqual(frame.kind, Kind.LIN_DATA)
        self.assertEqual(frame.id, 0x24)
        self.assertEqual(frame.status, 0x02)
        self.assertEqual(frame.data, bytes.fromhex("22 00 22 00 00 00 00 00"))
        self.assertEqual(frame.checksum, 0x57)
        # 0x57 is the real enhanced checksum for pid(0x24)
        self.assertEqual(
            lin_checksum(make_pid(0x24), frame.data, enhanced=True), 0x57)

    def test_adapter_layout_len_id_first(self):
        data = bytes.fromhex("11 22 33 44")
        raw = pack_lin_data(0x12, data, status=STATUS_ENHANCED)
        frame = parse_frame(raw)
        self.assertEqual(frame.kind, Kind.LIN_DATA)
        self.assertEqual(frame.id, 0x12)
        self.assertEqual(frame.data, data)
        self.assertEqual(frame.status, STATUS_ENHANCED)

    def test_short_frame_still_decodes(self):
        data = bytes.fromhex("DE AD")
        raw = pack_lin_data(0x11, data, status=STATUS_CLASSIC)
        frame = parse_frame(raw)
        self.assertEqual(frame.id, 0x11)
        self.assertEqual(frame.data, data)
        self.assertEqual(frame.status, STATUS_CLASSIC)

    def test_frame_table_entry_is_not_a_header_request(self):
        # Seen at startup: one record per configured id, no transmission.
        raw = bytes.fromhex("03 02 00 08 00 00 00 00 00 00 00 00 00")
        frame = parse_frame(raw)
        self.assertEqual(frame.kind, Kind.UNKNOWN)
        self.assertIn("frame table", frame.detail)

    def test_documented_header_is_still_a_request(self):
        frame = parse_frame(bytes.fromhex("03 00 07 00 00 00 00 00 00 00 00 00 03"))
        self.assertEqual(frame.kind, Kind.LIN_HEADER)
        self.assertEqual(frame.id, 0x07)

    def test_slave_table_record_is_six_bytes(self):
        # Captured from the tool right before every 从写 change / delete.
        raw = bytes.fromhex("04 02 03 32 00 32")
        self.assertEqual(_record_length(raw), 6)
        frame = parse_frame(raw)
        self.assertEqual(frame.kind, Kind.LIN_SLAVE_TABLE)
        self.assertEqual(frame.length, 6)

    def test_slave_write_entry_is_sixteen_bytes(self):
        raw = bytes.fromhex(
            "04 02 00 01 02 30 11 22 00 00 00 00 00 00 DB 02")
        self.assertEqual(_record_length(raw), 16)
        frame = parse_frame(raw)
        self.assertEqual(frame.kind, Kind.LIN_SLAVE_WRITE)
        self.assertEqual(frame.id, 0x30)
        self.assertEqual(frame.data, bytes.fromhex("11 22"))
        self.assertTrue(frame.enable)

    def test_table_download_with_two_entries_stays_aligned(self):
        raw = (pack_slave_table(1)
               + pack_slave_write(0x30, b"\x11\x22", True, 0, 0x02)
               + pack_slave_write(0x31, b"\x33", True, 0, 0x02))
        frames = StreamParser().feed(raw)
        self.assertEqual([f.kind for f in frames],
                         [Kind.LIN_SLAVE_TABLE, Kind.LIN_SLAVE_WRITE,
                          Kind.LIN_SLAVE_WRITE])
        self.assertEqual([frames[1].id, frames[2].id], [0x30, 0x31])


if __name__ == "__main__":
    unittest.main()
