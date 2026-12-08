"""Unit tests for the com0com virtual port helpers (no driver required)."""

import unittest

from zlg_lin_bridge import vport


class ParseListTests(unittest.TestCase):
    def test_single_pair(self):
        text = (
            "       CNCA0 PortName=COM20\n"
            "       CNCB0 PortName=COM21\n"
        )
        pairs = vport.parse_list(text)
        self.assertEqual(len(pairs), 1)
        self.assertEqual(pairs[0].index, 0)
        self.assertEqual(pairs[0].a_port, 20)
        self.assertEqual(pairs[0].b_port, 21)
        self.assertTrue(pairs[0].is_enabled)
        self.assertEqual(pairs[0].a_name, "COM20")

    def test_two_pairs_and_blanks(self):
        text = (
            "       CNCA0 PortName=COM20\n"
            "       CNCB0 PortName=COM21\n"
            "\n"
            "       CNCA1 PortName=COM30\n"
            "       CNCB1 PortName=COM31\n"
        )
        pairs = vport.parse_list(text)
        self.assertEqual([p.index for p in pairs], [0, 1])
        self.assertEqual(pairs[1].ports, [30, 31])

    def test_disabled_side(self):
        text = (
            "       CNCA1 PortName=\n"
            "       CNCB1 PortName=COM51\n"
        )
        pairs = vport.parse_list(text)
        self.assertIsNone(pairs[0].a_port)
        self.assertEqual(pairs[0].b_port, 51)
        self.assertFalse(pairs[0].is_enabled)
        self.assertEqual(pairs[0].a_name, "")

    def test_garbage_is_ignored(self):
        text = "Service com0com not installed\nnoise\nCNCX PortName=COM1\n"
        self.assertEqual(vport.parse_list(text), [])

    def test_second_pair_stays_second(self):
        # Index must come from the device name, not the line order.
        text = (
            "       CNCB2 PortName=COM62\n"
            "       CNCA2 PortName=COM61\n"
        )
        pairs = vport.parse_list(text)
        self.assertEqual(pairs[0].index, 2)
        self.assertEqual(pairs[0].a_port, 61)
        self.assertEqual(pairs[0].b_port, 62)


class PickFreeNumbersTests(unittest.TestCase):
    def test_skips_used_numbers(self):
        self.assertEqual(vport.pick_free_numbers(2, base=40, used={40, 41, 44}), [42, 43])

    def test_skips_in_the_middle(self):
        self.assertEqual(vport.pick_free_numbers(2, base=10, used={10, 11, 12}), [13, 14])

    def test_returns_consecutive_numbers(self):
        numbers = vport.pick_free_numbers(2, base=40, used=set())
        self.assertEqual(numbers[1], numbers[0] + 1)

    def test_raises_when_everything_is_taken(self):
        from unittest import mock

        with mock.patch.object(vport, "MAX_PORT_SEARCH", 5):
            with self.assertRaises(vport.VportError):
                vport.pick_free_numbers(2, base=1, used=set(range(1, 10)))


class PairTests(unittest.TestCase):
    def test_ports_property(self):
        self.assertEqual(vport.Pair(0, 20, 21).ports, [20, 21])
        self.assertEqual(vport.Pair(0, None, 21).ports, [21])

    def test_str(self):
        self.assertIn("COM20", str(vport.Pair(0, 20, 21)))
        self.assertIn("#3", str(vport.Pair(3, 20, 21)))


class WaitForReleaseTests(unittest.TestCase):
    def test_returns_true_when_nothing_is_listed(self):
        from unittest import mock

        with mock.patch.object(vport, "system_ports", return_value=[]):
            self.assertTrue(vport.wait_for_release({40, 41}, timeout=0.3))

    def test_gives_up_after_the_timeout(self):
        from unittest import mock

        with mock.patch.object(vport, "system_ports", return_value=[40, 41]):
            self.assertFalse(vport.wait_for_release({40, 41}, timeout=0.3))

    def test_empty_input_is_immediately_done(self):
        self.assertTrue(vport.wait_for_release([]))


class EnvironmentTests(unittest.TestCase):
    def test_system_ports_are_ints(self):
        for number in vport.system_ports():
            self.assertIsInstance(number, int)

    def test_used_numbers_include_com0com(self):
        used = vport.used_port_numbers()
        for number in vport.com0com_ports():
            self.assertIn(number, used)


if __name__ == "__main__":
    unittest.main()
