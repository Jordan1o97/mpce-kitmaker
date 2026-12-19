"""End-to-end smoke test: synthesise a tiny pack, build it, check the result.

Needs ffmpeg and an MPCe template (.xtd) in ~/Music/MPC/templates or $MPCE_TEMPLATE;
skips otherwise. Run:  python3 -m unittest discover -s tests
"""

import math
import shutil
import struct
import sys
import tempfile
import unittest
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mpce_kitmaker.build import Options, build, plan_kits  # noqa: E402
from mpce_kitmaker.scan import classify_words, scan, tokens  # noqa: E402
from mpce_kitmaker.template import Template, TemplateError, find_template, load_xtd  # noqa: E402
from mpce_kitmaker.vendor import make_xpn  # noqa: E402


def tone(path, freq, secs=0.2, rate=44100):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        n = int(secs * rate)
        w.writeframes(b"".join(struct.pack("<h", int(20000 * math.sin(2 * math.pi * freq * i / rate)
                                                     * math.exp(-i / rate * 12))) for i in range(n)))


class ClassifyTest(unittest.TestCase):
    def test_names(self):
        cases = {
            "Kick_Hard_01": "kick", "TrapSnare 3": "snare", "OpenHat2": "hat_open",
            "HH Closed 4": "hat_closed", "Open HH": "hat_open", "Rim Click": "rim",
            "808 Boom": "808", "Conga_1": "perc", "Crash_2": "cymbal", "Shaker 1": "shaker",
            "Riser Impact": "fx", "vox chop": "vox", "hardkick": "kick",
        }
        for name, cat in cases.items():
            self.assertEqual(classify_words(tokens(name)), cat, name)


class BuildTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if shutil.which("ffmpeg") is None:
            raise unittest.SkipTest("ffmpeg not installed")
        try:
            cls.template = Template(find_template())
        except TemplateError as e:
            raise unittest.SkipTest(str(e))

    def test_build(self):
        with tempfile.TemporaryDirectory() as td:
            pack = Path(td) / "Pack"
            for sub, name, n, f in [("Kicks", "Kick", 10, 60), ("Snares", "Snare", 5, 200),
                                    ("Hats", "HiHat", 6, 6000), ("Loops", "Beat 90bpm", 1, 100)]:
                (pack / sub).mkdir(parents=True)
                for i in range(n):
                    tone(pack / sub / f"{name} {i + 1}.wav", f + i * 3)
            result = scan(pack)
            self.assertEqual(len(result.hits["kick"]), 10)
            self.assertEqual(len(result.skipped), 1)  # the loop
            kits, _, _ = plan_kits(result, 8, 24)
            self.assertEqual(len(kits), 1)

            out = Path(td) / "out"
            report = build(pack, result, self.template, out,
                           Options(title="Smoke Test", manufacturer="Test"), log=lambda *_: None)
            folder = report.folder
            self.assertEqual(folder.name, "personal.test.smoketest")
            errors, warnings, _ = make_xpn.check(str(folder))
            self.assertEqual(errors, [])
            self.assertEqual(warnings, [])

            xtd = folder / "MPCe Kits" / "Kit-MPCe-Smoke Test 01.xtd"
            _, obj = load_xtd(xtd)
            data = obj["data"]
            pads = data["program"]["drum"]["instruments"]
            kick = pads[0]
            self.assertNotEqual(kick["layerCrossfade"], 0)
            self.assertEqual(len({l["sliceIndex"] for l in kick["layersv"]}), 5)
            data_dir = xtd.parent / "Kit-MPCe-Smoke Test 01_[TrackData]"
            for s in data["samples"]:
                self.assertTrue((data_dir / s["path"]).is_file(), s["path"])


if __name__ == "__main__":
    unittest.main()
