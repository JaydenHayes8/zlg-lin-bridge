"""Tests for the GUI helpers that do not need a display."""

import unittest

from zlg_lin_bridge import gui, protocol


class TokenTests(unittest.TestCase):
    def test_channel_tokens_english(self):
        self.assertEqual(gui.text_to_channel("both"), gui.BOTH_CHANNELS)
        self.assertEqual(gui.text_to_channel("auto"), gui.AUTO_CHANNEL)
        self.assertEqual(gui.text_to_channel("1"), 1)
        self.assertEqual(gui.text_to_channel("3"), gui.BOTH_CHANNELS)

    def test_channel_tokens_chinese(self):
        self.assertEqual(gui.text_to_channel("双通道"), gui.BOTH_CHANNELS)
        self.assertEqual(gui.text_to_channel("自动"), gui.AUTO_CHANNEL)
        self.assertEqual(gui.text_to_channel("0"), 0)

    def test_mode_tokens(self):
        self.assertTrue(gui.text_to_master("master"))
        self.assertTrue(gui.text_to_master("主站"))
        self.assertFalse(gui.text_to_master("slave"))
        self.assertFalse(gui.text_to_master("从站"))

    def test_mode_roundtrip(self):
        for lang in ("zh", "en"):
            for master in (True, False):
                text = gui.master_to_text(master, lang)
                self.assertEqual(gui.text_to_master(text), master)

    def test_checksum_tokens(self):
        self.assertEqual(gui.text_to_checksum("经典"), protocol.STATUS_CLASSIC)
        self.assertEqual(gui.text_to_checksum("classic"), protocol.STATUS_CLASSIC)
        self.assertEqual(gui.text_to_checksum("增强"), protocol.STATUS_ENHANCED)
        self.assertEqual(gui.text_to_checksum("enhanced"), protocol.STATUS_ENHANCED)

    def test_checksum_roundtrip(self):
        for lang in ("zh", "en"):
            for mode in (protocol.STATUS_CLASSIC, protocol.STATUS_ENHANCED):
                text = gui.checksum_to_text(mode, lang)
                self.assertEqual(gui.text_to_checksum(text), mode)

    def test_channel_to_text_is_language_neutral(self):
        self.assertEqual(gui.channel_to_text(gui.BOTH_CHANNELS), "both")
        self.assertEqual(gui.channel_to_text(gui.AUTO_CHANNEL), "auto")


class StringTableTests(unittest.TestCase):
    def test_both_languages_have_the_same_keys(self):
        self.assertEqual(sorted(gui.STRINGS["zh"]), sorted(gui.STRINGS["en"]))

    def test_no_empty_strings(self):
        for lang, table in gui.STRINGS.items():
            for key, value in table.items():
                self.assertTrue(value.strip(), f"{lang}.{key} is empty")

    def test_placeholders_match(self):
        import re

        for key, value in gui.STRINGS["zh"].items():
            zh = set(re.findall(r"\{(\w+)\}", value))
            en = set(re.findall(r"\{(\w+)\}", gui.STRINGS["en"][key]))
            self.assertEqual(zh, en, f"placeholder mismatch in {key}")

    def test_language_labels_are_mapped(self):
        labels = {code: label for label, code in gui.LANGUAGES}
        self.assertIn("zh", labels)
        self.assertIn("en", labels)


if __name__ == "__main__":
    unittest.main()
