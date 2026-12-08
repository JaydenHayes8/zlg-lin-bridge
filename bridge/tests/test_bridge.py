import unittest

from zlg_lin_bridge import protocol
from zlg_lin_bridge.bridge import Bridge, BridgeConfig
from zlg_lin_bridge.zlg_backend import LinMessage


class FakeSerial:
    def __init__(self):
        self.is_open = False
        self.writes = bytearray()
        self.incoming = bytearray()

    def open(self):
        self.is_open = True

    def close(self):
        self.is_open = False

    def read(self, size=256):
        # The bridge reader thread is not used in these tests; feed() drives it.
        return b""

    def write(self, data):
        self.writes.extend(data)
        return len(data)

    def feed(self, data):
        self.incoming.extend(data)


class FakeZlg:
    def __init__(self):
        self.calls = []
        self.started = False
        self.master = None
        self.baud = None
        self.checksum = None
        self.publishes = {}
        self.callback = None

    def open_device(self):
        self.calls.append(("open",))
        return "fake"

    def close_device(self):
        self.calls.append(("close",))

    def start(self, master, baud, checksum_mode):
        self.calls.append(("start", master, baud, checksum_mode))
        self.started = True
        self.master = master
        self.baud = baud
        self.checksum = checksum_mode

    def stop(self):
        self.calls.append(("stop",))
        self.started = False

    def send_header(self, frame_id):
        self.calls.append(("header", frame_id))

    def send_data(self, frame_id, data, checksum_mode=None):
        self.calls.append(("data", frame_id, bytes(data), checksum_mode))

    def set_publish(self, frame_id, data, checksum_mode=None):
        self.calls.append(("publish", frame_id, bytes(data), checksum_mode))
        self.publishes[frame_id] = bytes(data)

    def clear_publish(self, frame_id):
        self.calls.append(("clear", frame_id))
        self.publishes.pop(frame_id, None)

    def start_receive_thread(self, callback):
        self.callback = callback

    def stop_receive_thread(self):
        self.callback = None

    @property
    def is_started(self):
        return self.started

    def inject(self, msg):
        if self.callback:
            self.callback(msg)


def make_bridge(**overrides):
    cfg = BridgeConfig(serial_port="COM_TEST", sdk_dir=".", **overrides)
    serial = FakeSerial()
    zlg = FakeZlg()
    logs = []
    bridge = Bridge(cfg, zlg=zlg, serial_port=serial,
                    log=lambda level, text: logs.append((level, text)))
    bridge.start()
    return bridge, serial, zlg, logs


class BridgeTests(unittest.TestCase):
    def test_start_opens_serial_and_lin(self):
        bridge, serial, zlg, _ = make_bridge()
        self.assertTrue(serial.is_open)
        self.assertTrue(zlg.started)
        self.assertEqual(zlg.master, True)
        self.assertEqual(zlg.baud, 19200)
        bridge.stop()
        self.assertFalse(serial.is_open)

    def test_mode_and_baud_restart(self):
        bridge, serial, zlg, _ = make_bridge()
        bridge._handle_app_frame(protocol.parse_frame(protocol.pack_lin_mode(False)))
        self.assertFalse(zlg.master)
        self.assertIn(("stop",), zlg.calls)
        bridge._handle_app_frame(protocol.parse_frame(protocol.pack_lin_baud(9600)))
        self.assertEqual(zlg.baud, 9600)
        bridge.stop()

    def test_master_data_sends_publish_and_header_then_echo(self):
        bridge, serial, zlg, _ = make_bridge()
        raw = protocol.pack_lin_data(0x23, bytes.fromhex("66 00"), 0xF5, 0x02)
        bridge._handle_app_frame(protocol.parse_frame(raw))
        self.assertIn(("data", 0x23, bytes.fromhex("66 00"), 0x02), zlg.calls)
        # Nothing is echoed back: the device reports the transaction itself, so
        # synthesising a Header here would double every row in the tool.
        self.assertEqual(bytes(serial.writes), b"")
        bridge.stop()

    def test_slave_write_on_off(self):
        bridge, serial, zlg, _ = make_bridge()
        raw = protocol.pack_slave_write(0x10, bytes.fromhex("11 22"), True, 0x00, 0x02)
        bridge._handle_app_frame(protocol.parse_frame(raw))
        self.assertEqual(zlg.publishes[0x10], bytes.fromhex("11 22"))
        off = protocol.pack_slave_write(0x10, b"", False, 0x00, 0x02)
        bridge._handle_app_frame(protocol.parse_frame(off))
        self.assertNotIn(0x10, zlg.publishes)
        bridge.stop()

    def test_slave_empty_data_record_clears_the_response(self):
        """Clearing 浠庡啓 in the tool must stop the device from answering."""
        bridge, _, zlg, logs = make_bridge(master=False)
        raw = protocol.pack_slave_write(0x1A, bytes.fromhex("92 FF"), True, 0x00, 0x02)
        bridge._handle_app_frame(protocol.parse_frame(raw))
        self.assertEqual(zlg.publishes[0x1A], bytes.fromhex("92 FF"))

        empty = protocol.pack_lin_data(0x1A, b"", 0, 0x02)
        bridge._handle_app_frame(protocol.parse_frame(empty))
        self.assertNotIn(0x1A, zlg.publishes)
        self.assertIn(("clear", 0x1A), zlg.calls)
        self.assertTrue(any("Slave response OFF" in text for _, text in logs))
        bridge.stop()

    def test_slave_write_without_data_turns_the_response_off(self):
        bridge, _, zlg, _ = make_bridge(master=False)
        on = protocol.pack_slave_write(0x1A, bytes.fromhex("92 FF"), True, 0x00, 0x02)
        bridge._handle_app_frame(protocol.parse_frame(on))
        off = protocol.pack_slave_write(0x1A, b"", True, 0x00, 0x02)
        bridge._handle_app_frame(protocol.parse_frame(off))
        self.assertNotIn(0x1A, zlg.publishes)
        bridge.stop()

    def test_master_empty_data_record_still_requests_a_header(self):
        bridge, serial, zlg, _ = make_bridge()
        empty = protocol.pack_lin_data(0x23, b"", 0, 0x02)
        bridge._handle_app_frame(protocol.parse_frame(empty))
        self.assertIn(("header", 0x23), zlg.calls)
        self.assertEqual(bytes(serial.writes), b"")
        bridge.stop()

    def test_slave_response_is_shown_as_data(self):
        """Our own slave response must appear as a data row in the tool."""
        bridge, serial, zlg, _ = make_bridge(master=False)
        payload = bytes.fromhex("00 00 00 00 02 80 c0 ff")
        raw = protocol.pack_slave_write(0x1B, payload, True, 0, 0x02)
        bridge._handle_app_frame(protocol.parse_frame(raw))
        serial.writes.clear()
        # The device reports the answered call without payload.
        zlg.inject(LinMessage(kind="data", frame_id=0x1B, data=b"",
                              checksum=0, direction=0, status=0x02))
        crc = protocol.lin_checksum(protocol.make_pid(0x1B), payload, enhanced=True)
        self.assertEqual(bytes(serial.writes),
                         protocol.pack_lin_data(0x1B, payload, crc, 0x02))
        self.assertEqual(bridge.stats["lin_headers"], 0)
        bridge.stop()

    def test_slave_without_response_still_shows_header(self):
        bridge, serial, zlg, _ = make_bridge(master=False)
        zlg.inject(LinMessage(kind="data", frame_id=0x1B, data=b"",
                              checksum=0, direction=0, status=0x02))
        self.assertEqual(bytes(serial.writes),
                         protocol.pack_lin_data(0x1B, b"", None,
                                                protocol.STATUS_HEADER))
        self.assertEqual(bridge.stats["lin_headers"], 1)
        bridge.stop()

    def test_master_slave_response_echo_is_shown(self):
        """In master mode a 从写 answer is our own TX: it must still show."""
        bridge, serial, zlg, _ = make_bridge()          # master
        payload = bytes.fromhex("11 22")
        raw = protocol.pack_slave_write(0x1B, payload, True, 0, 0x02)
        bridge._handle_app_frame(protocol.parse_frame(raw))
        bridge._flush_slave_table()
        self.assertIn(0x1B, bridge._slave_ids)
        serial.writes.clear()
        # The device echoes the published answer as a transmitted frame.
        zlg.inject(LinMessage(kind="data", frame_id=0x1B, data=payload,
                              checksum=0, direction=1, status=0x02))
        crc = protocol.lin_checksum(protocol.make_pid(0x1B), payload, enhanced=True)
        self.assertEqual(bytes(serial.writes),
                         protocol.pack_lin_data(0x1B, payload, crc, 0x02))
        bridge.stop()

    def test_master_data_echo_is_still_suppressed(self):
        bridge, serial, zlg, _ = make_bridge()
        zlg.inject(LinMessage(kind="data", frame_id=0x24,
                              data=bytes.fromhex("01 02"), checksum=0,
                              direction=1, status=0x02))
        self.assertEqual(bytes(serial.writes), b"")
        bridge.stop()

    def test_repeated_logs_are_collapsed(self):
        bridge, _, _, logs = make_bridge()
        before = len(logs)
        for _ in range(6):
            bridge._log("error", "LIN error ID 0x24 stage=4")
        self.assertEqual(len(logs) - before, 1)
        bridge.stop()

    def test_different_logs_are_kept(self):
        bridge, _, _, logs = make_bridge()
        before = len(logs)
        bridge._log("error", "first")
        bridge._log("error", "second")
        self.assertEqual(len(logs) - before, 2)
        bridge.stop()

    def test_slave_table_add_then_delete(self):
        """The tool downloads its 浠庡啓 table; an empty download means delete."""
        bridge, _, zlg, _ = make_bridge(master=False)
        begin = protocol.pack_slave_table()
        entry = protocol.pack_slave_write(0x30, b"\x11\x22", True, 0, 0x02)
        for raw in (begin, entry):
            bridge._handle_app_frame(protocol.parse_frame(raw))
        bridge._flush_slave_table()
        self.assertEqual(zlg.publishes.get(0x30), b"\x11\x22")

        # Change the payload of the same id.
        begin = protocol.pack_slave_table(1)
        entry = protocol.pack_slave_write(0x30, b"\x33\x44", True, 0, 0x02)
        for raw in (begin, entry):
            bridge._handle_app_frame(protocol.parse_frame(raw))
        bridge._flush_slave_table()
        self.assertEqual(zlg.publishes.get(0x30), b"\x33\x44")

        # Delete: a download with no entries at all.
        bridge._handle_app_frame(protocol.parse_frame(protocol.pack_slave_table(2)))
        bridge._flush_slave_table()
        self.assertNotIn(0x30, zlg.publishes)
        self.assertEqual(bridge._publishes, {})
        bridge.stop()

    def test_slave_table_keeps_other_entries(self):
        """A table download carries every entry, so one begin covers them all."""
        bridge, _, zlg, _ = make_bridge(master=False)
        bridge._handle_app_frame(protocol.parse_frame(protocol.pack_slave_table()))
        for frame_id in (0x10, 0x11):
            entry = protocol.pack_slave_write(frame_id, b"\x01", True, 0, 0x02)
            bridge._handle_app_frame(protocol.parse_frame(entry))
        bridge._flush_slave_table()
        self.assertEqual(sorted(zlg.publishes), [0x10, 0x11])
        bridge.stop()

    def test_clear_publishes_drops_every_response(self):
        bridge, _, zlg, _ = make_bridge(master=False)
        for frame_id in (0x10, 0x1A):
            raw = protocol.pack_slave_write(frame_id, b"\x01\x02", True, 0x00, 0x02)
            bridge._handle_app_frame(protocol.parse_frame(raw))
        self.assertEqual(sorted(zlg.publishes), [0x10, 0x1A])
        cleared = bridge.clear_publishes()
        self.assertEqual(cleared, [0x10, 0x1A])
        self.assertEqual(zlg.publishes, {})
        self.assertEqual(bridge.clear_publishes(), [])
        bridge.stop()

    def test_rx_data_is_forwarded(self):
        bridge, serial, zlg, _ = make_bridge()
        data = bytes.fromhex("66 00")
        crc = protocol.lin_checksum(protocol.make_pid(0x23), data, enhanced=True)
        zlg.inject(LinMessage(kind="data", frame_id=0x23, pid=0xA3,
                              data=data, checksum=crc,
                              direction=0, status=0x02))
        expected = protocol.pack_lin_data(0x23, data, crc, 0x02)
        self.assertEqual(bytes(serial.writes), expected)
        bridge.stop()

    def test_missing_checksum_is_recomputed(self):
        """Some devices report 0 - the tool must still see a valid checksum."""
        bridge, serial, zlg, _ = make_bridge()
        data = bytes.fromhex("66 00")
        zlg.inject(LinMessage(kind="data", frame_id=0x23, pid=0xA3,
                              data=data, checksum=0,
                              direction=0, status=0x02))
        crc = protocol.lin_checksum(protocol.make_pid(0x23), data, enhanced=True)
        expected = protocol.pack_lin_data(0x23, data, crc, 0x02)
        self.assertEqual(bytes(serial.writes), expected)
        bridge.stop()

    def test_header_without_response_is_forwarded_as_header(self):
        """A call nobody answered must show up as a Header, not as data.

        The device reports such a frame with ``dataLen = 0``; forwarding it as
        a zero-length data record made the tool display "鎺ユ敹" plus a checksum
        error.
        """
        bridge, serial, zlg, _ = make_bridge()
        zlg.inject(LinMessage(kind="data", frame_id=0x0E, data=b"",
                              checksum=0, direction=0, status=0x02))
        self.assertEqual(bytes(serial.writes), protocol.pack_lin_data(0x0E, b"", None, protocol.STATUS_HEADER))
        self.assertEqual(bridge.stats["lin_headers"], 1)
        bridge.stop()

    def test_answered_frame_is_still_data(self):
        bridge, serial, zlg, _ = make_bridge()
        data = bytes.fromhex("37 22 00 00 00 00")
        zlg.inject(LinMessage(kind="data", frame_id=0x1A, data=data,
                              checksum=0x8C, direction=0, status=0x02))
        self.assertEqual(bytes(serial.writes),
                         protocol.pack_lin_data(0x1A, data, 0x8C, 0x02))
        self.assertEqual(bridge.stats["lin_headers"], 0)
        bridge.stop()

    def test_device_checksum_and_length_are_passed_through(self):
        """A real adapter forwards exactly what the device reports.

        Measured on hardware: the device reports 8 bytes (the buffer keeps
        stale bytes) and the frame's own checksum; CAN_LIN_Tool verifies with
        the length configured for that id, so truncating or recomputing here
        changes the value it sees and breaks the check.
        """
        bridge, serial, zlg, _ = make_bridge()
        data = bytes.fromhex("37 22 00 00 00 00 ff 00")
        zlg.inject(LinMessage(kind="data", frame_id=0x1A, data=data,
                              checksum=0x8C, direction=0, status=0x02))
        self.assertEqual(bytes(serial.writes),
                         protocol.pack_lin_data(0x1A, data, 0x8C, 0x02))
        bridge.stop()

    def test_unverifiable_checksum_is_still_passed_through(self):
        bridge, serial, zlg, _ = make_bridge()
        data = bytes.fromhex("00 00 00 00 02 80 c0 ff")
        zlg.inject(LinMessage(kind="data", frame_id=0x1B, data=data,
                              checksum=0x61, direction=0, status=0x02))
        self.assertEqual(bytes(serial.writes),
                         protocol.pack_lin_data(0x1B, data, 0x61, 0x02))
        self.assertEqual(bridge.stats["checksum_mismatch"], 1)
        bridge.stop()

    def test_valid_bus_checksum_wins_over_the_configured_mode(self):
        bridge, serial, zlg, _ = make_bridge(checksum=protocol.STATUS_CLASSIC)
        data = bytes.fromhex("11 22")
        crc = protocol.lin_checksum(protocol.make_pid(0x12), data, enhanced=True)
        zlg.inject(LinMessage(kind="data", frame_id=0x12, data=data,
                              checksum=crc, direction=0, status=0x02))
        # The device's checksum is passed through; the status byte comes from
        # the GUI setting (classic here).
        self.assertEqual(bytes(serial.writes),
                         protocol.pack_lin_data(0x12, data, crc,
                                                protocol.STATUS_CLASSIC))
        bridge.stop()

    def test_tx_echo_can_be_suppressed(self):
        bridge, serial, zlg, _ = make_bridge(echo_tx_frames=False)
        zlg.inject(LinMessage(kind="data", frame_id=0x23, data=b"\x01",
                              checksum=0, direction=1, status=0x02))
        self.assertEqual(bytes(serial.writes), b"")
        bridge.stop()

    def test_error_payload_is_never_forwarded(self):
        """Device error buffers carry stale bytes - they must not reach the tool.

        After a transmission the device reports e.g. ``dataLen=1, data=00,
        crc=00``; forwarding that gave the tool a one-byte garbage frame with
        "校验失败".
        """
        bridge, serial, zlg, _ = make_bridge()
        zlg.inject(LinMessage(kind="error", frame_id=0x23, pid=0xA3,
                              data=b"\x00", checksum=0, direction=0,
                              status=protocol.STATUS_ERROR,
                              err_stage=4, err_reason=1))
        self.assertEqual(bytes(serial.writes),
                         protocol.pack_lin_data(0x23, b"", None,
                                                protocol.STATUS_HEADER))
        bridge.stop()

    def test_error_after_a_shown_frame_is_dropped(self):
        bridge, serial, zlg, _ = make_bridge()
        data = bytes.fromhex("37 22 00 00 00 00")
        zlg.inject(LinMessage(kind="data", frame_id=0x1A, data=data,
                              checksum=0x8C, direction=1, status=0x02))
        # In master mode the echo is suppressed, so make it a slave response:
        bridge.config.master = False
        bridge._publishes[0x1A] = (data, 0x02)
        serial.writes.clear()
        zlg.inject(LinMessage(kind="data", frame_id=0x1A, data=b"",
                              checksum=0, direction=0, status=0x02))
        written = bytes(serial.writes)
        self.assertTrue(written)
        serial.writes.clear()
        # The error that follows the same transaction must be ignored.
        zlg.inject(LinMessage(kind="error", frame_id=0x1A, data=b"\x00",
                              checksum=0, direction=0,
                              status=protocol.STATUS_ERROR,
                              err_stage=4, err_reason=1))
        self.assertEqual(bytes(serial.writes), b"")
        bridge.stop()

    def test_error_without_data_is_a_header(self):
        """A call nobody answered arrives as an error with no data."""
        bridge, serial, zlg, _ = make_bridge()
        zlg.inject(LinMessage(kind="error", frame_id=0x0E, pid=0x8E,
                              data=b"", checksum=0, direction=0,
                              status=protocol.STATUS_ERROR,
                              err_stage=6, err_reason=1))
        self.assertEqual(bytes(serial.writes), protocol.pack_lin_data(0x0E, b"", None, protocol.STATUS_HEADER))
        self.assertEqual(bridge.stats["lin_headers"], 1)
        bridge.stop()

    def test_can_is_ignored(self):
        bridge, serial, zlg, logs = make_bridge()
        raw = bytes.fromhex("01 23 01 00 00 00 00 00 00 00 00 08 11 22 33 44 55 66 77 88")
        bridge._handle_app_frame(protocol.parse_frame(raw))
        self.assertEqual(bridge.stats["can_ignored"], 1)
        self.assertTrue(any("CAN records" in text for _, text in logs))
        bridge.stop()


if __name__ == "__main__":
    unittest.main()


