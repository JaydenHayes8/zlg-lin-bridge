import unittest

from zlg_lin_bridge import protocol
from zlg_lin_bridge.zlg_backend import (
    LinMessage,
    active_channels,
    pick_active_channel,
    probe_channels,
)


def data_msg(frame_id, payload=b"\x11\x22"):
    return LinMessage(kind="data", channel=0, frame_id=frame_id,
                      pid=protocol.make_pid(frame_id), data=payload,
                      checksum=0x0B, direction=0,
                      status=protocol.STATUS_ENHANCED)


class FakeBackend:
    def __init__(self, channel, messages=(), fail=None):
        self.channel = channel
        self._messages = list(messages)
        self._fail = fail
        self.master = None
        self.stopped = False
        self.closed = False

    def open_device(self):
        if self._fail == "open":
            raise RuntimeError("device is busy")
        return "fake"

    def start(self, master, baud, checksum_mode):
        if self._fail == "start":
            raise RuntimeError("LIN channel not supported")
        self.master = master

    def stop(self):
        self.stopped = True

    def close_device(self):
        self.closed = True

    def receive_once(self, max_count=100):
        out, self._messages = self._messages, []
        return out


def run_probe(backends, **kwargs):
    return probe_channels(
        ".",
        dwell=0.01,
        backend_factory=lambda ch: backends[ch],
        **kwargs,
    )


class ProbeTests(unittest.TestCase):
    def test_finds_channel_with_traffic(self):
        backends = {
            0: FakeBackend(0),
            1: FakeBackend(1, [data_msg(0x01), data_msg(0x01), data_msg(0x2A)]),
        }
        results = run_probe(backends)
        self.assertEqual([r.channel for r in results], [0, 1])
        self.assertEqual(results[0].frames, 0)
        self.assertEqual(results[1].frames, 3)
        self.assertEqual(results[1].ids, (0x01, 0x2A))
        self.assertEqual(pick_active_channel(results), 1)

    def test_probe_is_passive(self):
        backends = {0: FakeBackend(0), 1: FakeBackend(1)}
        run_probe(backends)
        self.assertIs(backends[0].master, False)
        self.assertIs(backends[1].master, False)
        self.assertTrue(backends[1].stopped)
        self.assertTrue(backends[1].closed)

    def test_counts_errors_as_activity(self):
        err = LinMessage(kind="error", channel=1, frame_id=0x05, pid=0xC5,
                         err_stage=4, err_reason=1,
                         status=protocol.STATUS_ERROR)
        results = run_probe({0: FakeBackend(0), 1: FakeBackend(1, [err])})
        self.assertEqual(results[1].errors, 1)
        self.assertEqual(results[1].ids, (0x05,))
        self.assertEqual(pick_active_channel(results), 1)

    def test_unavailable_channel_does_not_stop_probe(self):
        results = run_probe({
            0: FakeBackend(0, fail="open"),
            1: FakeBackend(1, [data_msg(0x10)]),
        })
        self.assertIn("busy", results[0].error)
        self.assertEqual(results[0].frames, 0)
        self.assertEqual(results[1].frames, 1)
        self.assertEqual(pick_active_channel(results), 1)

    def test_start_failure_reports_error(self):
        results = run_probe({0: FakeBackend(0, fail="start"),
                             1: FakeBackend(1)})
        self.assertIn("not supported", results[0].error)
        self.assertEqual(pick_active_channel(results, default=0), 0)

    def test_silent_bus_uses_default(self):
        results = run_probe({0: FakeBackend(0), 1: FakeBackend(1)})
        self.assertEqual(pick_active_channel(results), 0)
        self.assertEqual(pick_active_channel(results, default=-1), -1)
        self.assertEqual(active_channels(results), [])

    def test_two_busy_channels_are_reported_as_ambiguous(self):
        results = run_probe({
            0: FakeBackend(0, [data_msg(0x01)]),
            1: FakeBackend(1, [data_msg(0x01), data_msg(0x02), data_msg(0x03)]),
        })
        # Both are active, so callers must not silently trust the guess.
        self.assertEqual(active_channels(results), [0, 1])
        self.assertEqual(pick_active_channel(results), 1)

    def test_one_busy_channel_is_unambiguous(self):
        results = run_probe({0: FakeBackend(0),
                             1: FakeBackend(1, [data_msg(0x01)])})
        self.assertEqual(active_channels(results), [1])

    def test_summary_is_human_readable(self):
        results = run_probe({0: FakeBackend(0), 1: FakeBackend(1, [data_msg(0x01)])})
        self.assertIn("LIN1: 1 data", results[1].summary())
        self.assertIn("0x01", results[1].summary())
        results = run_probe({0: FakeBackend(0, fail="open"), 1: FakeBackend(1)})
        self.assertIn("unavailable", results[0].summary())


if __name__ == "__main__":
    unittest.main()
