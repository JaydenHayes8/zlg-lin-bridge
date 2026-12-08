"""Unit tests for the elevated com0com helper (no driver / no UAC required)."""

import os
import tempfile
import unittest
from pathlib import Path

from zlg_lin_bridge import vport
from zlg_lin_bridge import vport_agent


class AllocationTests(unittest.TestCase):
    def test_first_channel_gets_the_base_pair(self):
        self.assertEqual(vport_agent._allocate_pair(40, set(), 0), (40, 41, False))

    def test_second_channel_gets_the_next_pair(self):
        self.assertEqual(vport_agent._allocate_pair(40, {40, 41}, 1), (42, 43, False))

    def test_occupied_base_moves_to_the_next_even_pair(self):
        # A real adapter already owns COM40 -> use COM42/43, not COM41/42.
        self.assertEqual(vport_agent._allocate_pair(40, {40}, 0), (42, 43, True))

    def test_occupied_second_port_also_moves(self):
        self.assertEqual(vport_agent._allocate_pair(40, {41}, 0), (42, 43, True))

    def test_two_channels_never_share_numbers(self):
        used: set[int] = set()
        picks = []
        for slot in range(2):
            app, bridge, _ = vport_agent._allocate_pair(40, used, slot)
            picks.append((app, bridge))
            used |= {app, bridge}
        self.assertEqual(picks, [(40, 41), (42, 43)])

    def test_moves_downstream_when_a_pair_is_taken(self):
        used = {40, 41, 42, 43}
        self.assertEqual(vport_agent._allocate_pair(40, used, 1), (44, 45, True))


class PairConversionTests(unittest.TestCase):
    def test_entry_becomes_pair(self):
        pair = vport_agent.AgentSession._to_pair(
            {"index": 3, "ports": [41, 40], "app_port": "COM40",
             "bridge_port": "COM41"})
        self.assertEqual(pair.index, 3)
        self.assertEqual(pair.a_port, 40)
        self.assertEqual(pair.b_port, 41)

    def test_missing_ports(self):
        pair = vport_agent.AgentSession._to_pair({"index": 0, "ports": []})
        self.assertIsNone(pair.a_port)
        self.assertIsNone(pair.b_port)


class PairPresenceTests(unittest.TestCase):
    def test_no_targets_means_gone(self):
        self.assertFalse(vport_agent.AgentSession._pairs_present(set()))

    def test_unknown_state_keeps_waiting(self):
        from unittest import mock

        with mock.patch.object(vport, "list_pairs", side_effect=vport.VportError("x")):
            self.assertTrue(vport_agent.AgentSession._pairs_present({(40, 41)}))


class ProcessTests(unittest.TestCase):
    def test_current_process_is_alive(self):
        self.assertTrue(vport_agent.parent_alive(os.getpid()))

    def test_absent_process_is_not_alive(self):
        self.assertFalse(vport_agent.parent_alive(0))

    def test_impossible_pid(self):
        self.assertFalse(vport_agent.parent_alive(4_000_000_000))


class JsonTests(unittest.TestCase):
    def test_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            vport_agent._write_json(path, {"phase": "installed", "pairs": [1, 2]})
            self.assertEqual(vport_agent._read_json(path),
                             {"phase": "installed", "pairs": [1, 2]})

    def test_missing_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(vport_agent._read_json(Path(tmp) / "nope.json"))


class QuotingTests(unittest.TestCase):
    def test_single_quotes_are_doubled(self):
        self.assertEqual(vport_agent._ps_quote("C:\\a b"), "'C:\\a b'")
        self.assertEqual(vport_agent._ps_quote("it's"), "'it''s'")


class CleanupMatchingTests(unittest.TestCase):
    def test_skips_pair_whose_index_was_recycled(self):
        from unittest import mock

        pairs = [vport.Pair(0, 50, 51)]
        with mock.patch.object(vport, "list_pairs", return_value=pairs), \
                mock.patch.object(vport, "remove_pair") as remove:
            self.assertFalse(vport_agent._remove_pair_if_matches(0, [40, 41]))
            remove.assert_not_called()

    def test_removes_matching_pair(self):
        from unittest import mock

        pairs = [vport.Pair(0, 40, 41)]
        with mock.patch.object(vport, "list_pairs", return_value=pairs), \
                mock.patch.object(vport, "remove_pair") as remove:
            self.assertTrue(vport_agent._remove_pair_if_matches(0, [40, 41]))
            remove.assert_called_once_with(0)


if __name__ == "__main__":
    unittest.main()
