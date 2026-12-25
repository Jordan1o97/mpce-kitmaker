"""End-to-end smoke test: synthesise a tiny pack, build it, check the result.

Needs ffmpeg and a recipe library (run `mpce-kitmaker learn` first, or keep MPCe kits in
~/Music/MPC/packs or ~/Music/MPC/templates); skips otherwise. Run:  python3 -m unittest discover -s tests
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

from mpce_kitmaker import library  # noqa: E402
from mpce_kitmaker.build import Options, build, plan  # noqa: E402
from mpce_kitmaker.scan import classify_words, detect_bpm, detect_key, melodic_role, scan, tokens  # noqa: E402
from mpce_kitmaker.template import load_xtd  # noqa: E402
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

    def test_melodic_and_keys(self):
        # mis-encoded separators between note and mode (seen in a commercial pack)
        self.assertEqual(detect_key("Drop Loop 16 Pt B - 150 BPM G#\u2564\u041fMin"), detect_key("Loop G# Min"))
        self.assertEqual(melodic_role(tokens("Rhodes Chord 3")), "keys")
        self.assertEqual(melodic_role(tokens("Ambient Pad Bbm")), "texture")
        self.assertEqual(melodic_role(tokens("Reese Bass C")), "bass")
        self.assertEqual(detect_key("Pad Bbm"), ("A#", True))
        self.assertEqual(detect_key("Keys_F#_min"), ("F#", True))
        self.assertEqual(detect_key("Snare A"), None)
        self.assertEqual(detect_bpm("Drum Loop 90bpm"), 90.0)
        self.assertEqual(detect_bpm("Loop_128_Am"), 128.0)


class AgentInterfaceTest(unittest.TestCase):
    def test_guide_and_scan_json(self):
        import io
        import json
        from contextlib import redirect_stdout
        from mpce_kitmaker import cli, guide

        d = guide.as_dict()
        self.assertEqual([s["step"] for s in d["steps"]], list(range(1, len(d["steps"]) + 1)))
        self.assertIn("ready", d["status"])
        with tempfile.TemporaryDirectory() as td:
            pack = Path(td) / "Pack"
            (pack / "Loops").mkdir(parents=True)
            (pack / "Drums").mkdir()
            tone(pack / "Loops" / "Groove.wav", 100, 1.0)  # loop with no BPM
            for i in range(4):
                tone(pack / "Drums" / f"thing {i}.wav", 300 + i)  # unclear names
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = cli.main(["scan", str(pack), "--json"])
            self.assertEqual(code, 0)
            out = json.loads(buf.getvalue())
            ids = {i["id"] for i in out["issues"]}
            self.assertIn("loops_without_bpm", ids)
            self.assertIn("unclear_names", ids)
            buf = io.StringIO()
            with redirect_stdout(buf):
                self.assertEqual(cli.main(["scan", str(pack / "missing"), "--json"]), 1)
            self.assertFalse(json.loads(buf.getvalue())["ok"])


class BuildTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if shutil.which("ffmpeg") is None:
            raise unittest.SkipTest("ffmpeg not installed")
        try:
            cls.lib = library.load()
        except library.LibraryError:
            try:
                cls.lib = library.Library(library.learn(library.DEFAULT_SOURCES, log=lambda *_: None))
            except library.LibraryError as e:
                raise unittest.SkipTest(str(e))

    def test_build(self):
        with tempfile.TemporaryDirectory() as td:
            pack = Path(td) / "Pack"
            for sub, name, n, f, secs in [("Kicks", "Kick", 10, 60, 0.2), ("Snares", "Snare", 5, 200, 0.2),
                                          ("Hats", "HiHat", 6, 6000, 0.2), ("Keys", "Piano Chord", 6, 262, 1.0),
                                          ("Bass", "Sub Bass Cm", 1, 55, 1.0),
                                          ("Loops", "Beat 90bpm", 2, 100, 2.0)]:
                (pack / sub).mkdir(parents=True)
                for i in range(n):
                    tone(pack / sub / f"{name} {i + 1}.wav", f + i * 3, secs)
            result = scan(pack)
            self.assertEqual(len(result.hits["kick"]), 10)
            self.assertEqual(len(result.melodic["keys"]), 6)
            self.assertEqual(len(result.melodic["bass"]), 1)
            self.assertEqual(len(result.loops), 2)

            opts = Options(title="Smoke Test", manufacturer="Test", previews=False, drums="full")
            kits, _, _ = plan(result, self.lib, opts)
            kinds = {k.kind for k in kits}
            self.assertEqual(kinds, {"preset", "group", "instrument"})  # default mode: full
            groups = {k.name.split("All ", 1)[1] for k in kits if k.kind == "group"}
            self.assertTrue({"Drums", "One Shots", "Drum Loops"} <= groups, groups)
            presets_only, _, _ = plan(result, self.lib, Options(title="Smoke Test", mode="presets"))
            self.assertNotIn("group", {k.kind for k in presets_only})

            # 21 drum one-shots = drum-light: presets leave the drums out, plus one drum kit
            from mpce_kitmaker.build import drum_stock
            self.assertTrue(drum_stock(result)[0])
            light, _, _ = plan(result, self.lib, Options(title="Smoke Test", mode="presets"))
            drum_kits = [k for k in light if k.drum_kit]
            self.assertEqual(len(drum_kits), 1)
            drum_roles = {"kick", "snare", "clap", "hat_closed", "hat_open", "cymbal", "808"}
            for k in light:
                if k.kind == "preset" and not k.drum_kit:
                    cats = {h.category for p in k.pads.values() for h in p.hits if h is not None}
                    self.assertFalse(cats & drum_roles, (k.name, cats))

            report = build(pack, result, self.lib, Path(td) / "out", opts, log=lambda *_: None)
            folder = report.folder
            self.assertEqual(folder.name, "personal.test.smoketest")
            errors, warnings, _ = make_xpn.check(str(folder))
            self.assertEqual(errors, [])
            self.assertEqual(warnings, [])

            xtds = sorted(folder.glob("*/*.xtd"))
            self.assertEqual(len(xtds), len(report.kits))
            for xtd in xtds:
                _, obj = load_xtd(xtd)
                data = obj["data"]
                names = {s["name"] for s in data["samples"]}
                used = [i for i in data["program"]["drum"]["instruments"]
                        if any(l["sampleName"] for l in i["layersv"])]
                self.assertTrue(used, xtd.name)
                for inst in used:
                    for layer in inst["layersv"]:
                        if layer["sampleName"]:
                            self.assertIn(layer["sampleName"], names)
                            self.assertTrue((xtd.parent / f"{xtd.stem}_[TrackData]" /
                                             layer["sampleFile"]).is_file())

            _, obj = load_xtd(sorted((folder / "MPCe Kits").glob("*.xtd"))[0])
            kick = obj["data"]["program"]["drum"]["instruments"][0]
            self.assertTrue(any(m.get("link.source") in (29, 30, 31, 41, 42, 43) for m in kick["modLinks"])
                            or kick.get("articulationUseXY"))
            prog = obj["data"]["program"]
            self.assertEqual(prog["programPads"]["pads"]["value0"], self.lib.colour("kick"))
            self.assertFalse(kick["warpEnable"])
            self.assertTrue((folder / "One Shots" / "Kick").is_dir())
            self.assertTrue((folder / "Loops").is_dir())


if __name__ == "__main__":
    unittest.main()
