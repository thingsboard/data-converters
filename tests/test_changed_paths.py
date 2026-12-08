import os
import subprocess
import sys
import tempfile
import unittest

from ci.changed_paths import Change, classify, parse_raw_diff


class ChangedPathsTest(unittest.TestCase):
    def test_converter_dir_from_payload_change(self):
        c = classify([Change("VENDORS/Elsys/ERS/TTN/uplink/payload_2.json", "100644", False)])
        self.assertEqual(c.converter_dirs, {"VENDORS/Elsys/ERS/TTN/uplink"})

    def test_outside_vendors(self):
        c = classify([Change(".github/workflows/x.yml", "100644", False)])
        self.assertEqual(c.outside, [".github/workflows/x.yml"])

    def test_symlink_refused(self):
        c = classify([Change("VENDORS/A/B/TTN/uplink/payload.json", "120000", False)])
        self.assertEqual(c.symlinks, ["VENDORS/A/B/TTN/uplink/payload.json"])

    def test_control_characters_refused(self):
        c = classify([Change("VENDORS/A/B/TTN/uplink/a\nb.json", "100644", False),
                      Change("VENDORS/A/B/TTN/uplink/a\x1bb.json", "100644", False),
                      Change("VENDORS/A/B/TTN/uplink/a\x7fb.json", "100644", False)])
        self.assertEqual(len(c.control_chars), 3)
        self.assertEqual(c.converter_dirs, set())

    def test_cli_control_characters_message_is_printable(self):
        raw = (b":100644 100644 a b M\x00VENDORS/A/B/TTN/uplink/a\nb.json\x00"
               b":100644 100644 a b M\x00.github/\x1b[31m.yml\x00")
        with tempfile.TemporaryDirectory() as d:
            raw_file, out_file = os.path.join(d, "raw"), os.path.join(d, "out")
            with open(raw_file, "wb") as f:
                f.write(raw)
            script = os.path.join(os.path.dirname(__file__), "..", "ci", "changed_paths.py")
            p = subprocess.run([sys.executable, script, raw_file, out_file],
                               capture_output=True, text=True)
        self.assertEqual(p.returncode, 1)
        self.assertIn("control characters", p.stdout)
        self.assertNotIn("\x1b", p.stdout)
        self.assertEqual([ch for ch in p.stdout if ord(ch) < 0x20 and ch != "\n"], [])
        self.assertEqual(p.stdout.count("\n"), 1)

    def test_device_level_change_runs_nothing(self):
        c = classify([Change("VENDORS/A/B/info.json", "100644", False)])
        self.assertEqual(c.converter_dirs, set())

    def test_parse_nul_separated_with_spaces_and_unicode(self):
        raw = b":100644 100644 aaa bbb M\x00VENDORS/Acme Corp/\xc3\xa9/TTN/uplink/converter.json\x00"
        self.assertEqual(parse_raw_diff(raw)[0].path, "VENDORS/Acme Corp/é/TTN/uplink/converter.json")

    def test_parse_deleted(self):
        raw = b":100644 000000 aaa 000 D\x00VENDORS/A/B/TTN/uplink/converter.json\x00"
        ch = parse_raw_diff(raw)[0]
        self.assertTrue(ch.deleted)
        self.assertEqual(ch.new_mode, "000000")

    def test_truncated_record_raises(self):
        with self.assertRaises(ValueError):
            parse_raw_diff(b":100644 100644 aaa bbb M\x00")

    def test_malformed_meta_raises(self):
        with self.assertRaises(ValueError):
            parse_raw_diff(b"100644 100644 aaa bbb M\x00a\x00")
        with self.assertRaises(ValueError):
            parse_raw_diff(b":100644 100644 aaa\x00a\x00")

    def test_cli_outside_and_converter(self):
        raw = (b":100644 100644 a b M\x00VENDORS/A/B/TTN/uplink/converter.json\x00"
               b":100644 100644 a b M\x00.github/x.yml\x00")
        with tempfile.TemporaryDirectory() as d:
            raw_file, out_file = os.path.join(d, "raw"), os.path.join(d, "out")
            with open(raw_file, "wb") as f:
                f.write(raw)
            script = os.path.join(os.path.dirname(__file__), "..", "ci", "changed_paths.py")
            p = subprocess.run([sys.executable, script, raw_file, out_file],
                               capture_output=True, text=True)
            with open(out_file, encoding="utf-8") as f:
                out = f.read()
        self.assertEqual(p.returncode, 0)
        self.assertEqual(p.stdout.strip(),
                         "::warning::Files outside VENDORS/ are not checked here, a maintainer reviews them: "
                         ".github/x.yml")
        self.assertEqual(out, "VENDORS/A/B/TTN/uplink\n")

    def test_cli_usage(self):
        script = os.path.join(os.path.dirname(__file__), "..", "ci", "changed_paths.py")
        p = subprocess.run([sys.executable, script], capture_output=True, text=True)
        self.assertEqual(p.returncode, 2)


if __name__ == "__main__":
    unittest.main()
