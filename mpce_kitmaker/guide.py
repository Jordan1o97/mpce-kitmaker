"""The recommended workflow, for people and AI agents: `mpce-kitmaker guide [--json]`.

Three parts: STEPS (what to run, in order), RULES (how to decide options from what a scan
shows), and live checks of this machine (ffmpeg, library, Python) via `status()`.
`diagnose()` turns one pack's scan into concrete issues and suggested options.
"""

import shutil
import sys
from pathlib import Path

from . import __version__, library
from .scan import MELODIC_LABELS

DEFAULT_PACK_ROOTS = [Path.home() / "Music" / "MPC" / "packs"]

STEPS = [
    {"step": 1, "name": "status",
     "run": "./mpce-kitmaker guide --json",
     "goal": "Check ffmpeg, the recipe library and Python before doing anything.",
     "done_when": "status.ready is true. If library.stale or library.exists is false, do step 2."},
    {"step": 2, "name": "learn",
     "run": "./mpce-kitmaker learn --json",
     "goal": "Build/refresh the pad-recipe library from MPCe kits the user owns "
             "(~/Music/MPC/packs and ~/Music/MPC/templates).",
     "done_when": "recipes > 0. Rerun whenever the user adds MPCe kits or expansions."},
    {"step": 3, "name": "scan",
     "run": "./mpce-kitmaker scan <pack> --json",
     "goal": "See how the pack sorts (drums / melodic / loops), what would be built, and the "
             "'issues' list with suggested options.",
     "done_when": "You have read every issue and chosen options. Nothing is written."},
    {"step": 4, "name": "fix or choose options",
     "run": "(no command) apply RULES to the scan's issues",
     "goal": "Decide title, manufacturer, genre, --mode, --skip, --instruments, --strict-names, "
             "--cover (ask the user for pack art if the pack has none). "
             "Never rename or move files in the user's pack without asking.",
     "done_when": "A build command is chosen. Rescan if options affect sorting."},
    {"step": 5, "name": "build",
     "run": "./mpce-kitmaker build <pack> -t \"<Title>\" -m \"<Manufacturer>\" --json "
            "(or: build-all <folder of packs> --json)",
     "goal": "Write the expansion folder into ~/Music/MPC/Expansions/<identifier>/.",
     "done_when": "ok is true and validation.errors is empty. Report warnings to the user."},
    {"step": 6, "name": "verify",
     "run": "python3 ../mpc-sdk/features/formats/expansions/examples/tools/make_xpn.py "
            "--check --strict <expansion folder>",
     "goal": "Optional second check with Akai's own validator (build already runs it).",
     "done_when": "Prints ok."},
    {"step": 7, "name": "install",
     "run": "./mpce-kitmaker build ... --install-to /Volumes/<DRIVE>  (or copy the folder to "
            "<DRIVE>/Expansions/)",
     "goal": "Put the expansion on the MPC's SD card / USB drive. Only with the user's go-ahead "
             "and a drive they named.",
     "done_when": "The user confirms it shows in Browser > Expansions and the pads respond to "
                  "position (Live III / XL, MPC 3.11+)."},
]

RULES = [
    {"if": "library missing or stale", "then": "run `learn` before scan/build."},
    {"if": "many drum files filed as perc because their names say nothing "
           "(issue 'unclear_names')",
     "then": "run `scan -v` to list them; if they are not drums (e.g. melodic or loops in "
             "badly named folders) consider --strict-names, else accept (they become perc)."},
    {"if": "loops without a BPM in the name (issue 'loops_without_bpm')",
     "then": "they still build but play unwarped. Tell the user; offer renaming only with "
             "their OK."},
    {"if": "bass/pad sounds without a key (issue 'instruments_without_key')",
     "then": "tuned instrument kits assume C (minor ladder). Fine to proceed; mention it."},
    {"if": "pack has many melodic sounds outside bass/pads and the user wants playable "
           "instruments", "then": "add --instruments all."},
    {"if": "choosing what to build",
     "then": "default --mode full = presets (16-pad MPCe kits blending drums, one-shots and "
             "loops, one per song/BPM+key, plus tuned instruments) AND groups (one kit per type "
             "holding every sound: all drums, one-shots, vocals, drum/melodic/vocal loops). "
             "--mode presets or --mode groups for just one half."},
    {"if": "scan flags 'drum_light' (too few drum one-shots: under 24, or under 4 kicks, "
           "snares/claps or hats)",
     "then": "flag it to the user as a recommendation. Default --drums auto then builds presets "
             "from melodic sounds and percussion only (row 1 perc + bass, rows 2-3 one-shots and "
             "vocals, row 4 loops) plus ONE 'Drums & Perc' kit with every drum and percussion "
             "sound. Use --drums full only if the user wants drums on every preset anyway."},
    {"if": "the user only wants some kit types",
     "then": "--skip preset|instrument|group (repeatable); --add drum|melodic|loop adds "
             "single-type 16-pad kits."},
    {"if": "the pack has no cover art (build reports cover: generated)",
     "then": "ask the user for an image; save it outside the pack (e.g. ~/Music/MPC/covers/) "
             "and pass --cover <file>."},
    {"if": "the user wants different random pad designs", "then": "--seed <anything>."},
    {"if": "genre in kit names is wrong or missing", "then": "--genre <Genre>."},
    {"if": "rebuilding an existing expansion", "then": "add --force; keep the same --identifier "
                                                       "and bump --version."},
    {"if": "a folder of many packs", "then": "use build-all; folders that already contain "
                                             "Expansion.xml are skipped automatically."},
    {"if": "build fails with an XML/pyexpat error",
     "then": "run through ./mpce-kitmaker (it picks a working Python) or set "
             "MPCE_PYTHON=/usr/bin/python3."},
]

NEVER = [
    "Never commit, upload or share the recipe library (~/Music/MPC/library), the user's packs, "
    "templates, generated kits or audio. They are derived from commercial content.",
    "Never modify files inside the user's sample packs.",
    "Never install to a drive the user didn't name, and never delete existing expansions on it.",
]


def _newest_xtd(roots):
    newest = 0.0
    for root in roots:
        root = Path(root).expanduser()
        if root.is_dir():
            for p in root.rglob("*.xtd"):
                try:
                    newest = max(newest, p.stat().st_mtime)
                except OSError:
                    pass
    return newest


def status(library_path=library.DEFAULT_LIBRARY):
    lib_path = Path(library_path).expanduser()
    lib = {"path": str(lib_path), "exists": lib_path.is_file()}
    if lib["exists"]:
        try:
            loaded = library.load(lib_path)
            lib["recipes"] = len(loaded.recipes)
            lib["kits"] = len(loaded.skeletons)
            lib["roles"] = {role: n for role, (n, _) in loaded.stats().items()}
            lib["stale"] = _newest_xtd(library.DEFAULT_SOURCES) > lib_path.stat().st_mtime
        except Exception as e:  # noqa: BLE001
            lib["error"] = str(e)
            lib["stale"] = True
    ff = shutil.which("ffmpeg")
    try:
        import xml.parsers.expat  # noqa: F401
        xml_ok = True
    except ImportError:
        xml_ok = False
    ready = bool(ff and xml_ok and lib.get("exists") and not lib.get("error"))
    return {
        "version": __version__,
        "python": sys.version.split()[0],
        "python_xml_ok": xml_ok,
        "ffmpeg": ff,
        "library": lib,
        "default_output": str(Path.home() / "Music" / "MPC" / "Expansions"),
        "ready": ready,
    }


def diagnose(result):
    """Issues in a scanned pack, each with a suggestion an agent can act on."""
    issues = []
    drums = [h for hs in result.hits.values() for h in hs]
    guessed = [h for h in drums if h.guessed]
    if drums and len(guessed) / len(drums) > 0.25:
        issues.append({
            "id": "unclear_names", "severity": "warn",
            "detail": f"{len(guessed)} of {len(drums)} drum files have names that don't say what "
                      "they are; they were filed as Perc.",
            "suggest": "Check with `scan -v`. Use --strict-names to leave them out.",
            "files": [h.rel for h in guessed[:20]]})
    from .build import drum_stock, LIGHT_MIN_DRUMS, LIGHT_MIN_EACH
    light, _, why = drum_stock(result)
    if light:
        issues.append({
            "id": "drum_light", "severity": "recommend",
            "detail": f"Drum-light pack: {why}. Full drum presets need {LIGHT_MIN_DRUMS}+ drum "
                      f"one-shots with {LIGHT_MIN_EACH}+ kicks, snares/claps and hats.",
            "suggest": "Default --drums auto builds melodic & percussion presets plus one "
                       "Drums & Perc kit. Tell the user; recommend pairing it with a drum pack. "
                       "--drums full forces drums onto every preset."})
    no_bpm = [h for h in result.loops if not h.bpm]
    if no_bpm:
        issues.append({
            "id": "loops_without_bpm", "severity": "info",
            "detail": f"{len(no_bpm)} loop(s) have no BPM in the name; their pads won't warp.",
            "suggest": "Fine to build. Renaming them with the BPM (e.g. 'Groove 92bpm') would "
                       "enable warping - only with the user's OK.",
            "files": [h.rel for h in no_bpm[:20]]})
    inst = result.melodic["bass"] + result.melodic["texture"]
    no_key = [h for h in inst if not h.key]
    if no_key:
        issues.append({
            "id": "instruments_without_key", "severity": "info",
            "detail": f"{len(no_key)} bass/pad sound(s) have no key in the name; their tuned "
                      "kits assume C minor.",
            "suggest": "Proceed, and mention it to the user.",
            "files": [h.rel for h in no_key[:20]]})
    other = sum(len(v) for r, v in result.melodic.items() if r not in ("bass", "texture"))
    if other >= 4:
        fams = ", ".join(MELODIC_LABELS[r] for r, v in result.melodic.items()
                         if v and r not in ("bass", "texture"))
        issues.append({
            "id": "melodic_as_instruments", "severity": "option",
            "detail": f"{other} melodic one-shots ({fams}) become X/Y melodic kits; only bass "
                      "and pads become tuned 16-pad instruments by default.",
            "suggest": "Add --instruments all for a playable scale kit from each of them "
                       "(up to --max-instruments)."})
    if not drums and not result.melodic_count() and not result.loops:
        issues.append({"id": "empty", "severity": "error",
                       "detail": "No usable audio found.",
                       "suggest": "Check the folder path; supported: wav aif aiff flac mp3 ogg m4a."})
    long_skips = [r for r, why in result.skipped if why.startswith(("too long", "melodic file too long",
                                                                      "loop too long"))]
    if long_skips:
        issues.append({
            "id": "skipped_long_files", "severity": "info",
            "detail": f"{len(long_skips)} file(s) skipped for length.",
            "suggest": "Raise --max-seconds for longer drum hits if they matter.",
            "files": long_skips[:20]})
    return issues


def as_dict(library_path=library.DEFAULT_LIBRARY):
    return {"tool": "mpce-kitmaker", "status": status(library_path), "steps": STEPS,
            "rules": RULES, "never": NEVER,
            "json_flag": "learn, library, scan, build and build-all accept --json: the result is "
                         "one JSON object on stdout; progress goes to stderr; exit code 1 on error "
                         "with {\"ok\": false, \"error\": ...}."}


def as_text(library_path=library.DEFAULT_LIBRARY):
    d = as_dict(library_path)
    st = d["status"]
    lib = st["library"]
    lines = [f"mpce-kitmaker {st['version']} - recommended workflow", "",
             "Status on this machine:",
             f"  ffmpeg:   {st['ffmpeg'] or 'MISSING (brew install ffmpeg)'}",
             f"  python:   {st['python']} (XML {'ok' if st['python_xml_ok'] else 'BROKEN - use ./mpce-kitmaker'})",
             f"  library:  " + (f"{lib.get('recipes', 0)} recipes from {lib.get('kits', 0)} kits"
                                + (" - STALE, rerun learn" if lib.get("stale") else "")
                                if lib["exists"] else "MISSING - run: ./mpce-kitmaker learn"),
             f"  ready:    {'yes' if st['ready'] else 'no'}", "", "Steps:"]
    for s in d["steps"]:
        lines += [f"  {s['step']}. {s['name']}: {s['run']}",
                  f"     {s['goal']}",
                  f"     done when: {s['done_when']}"]
    lines += ["", "Decision rules:"]
    lines += [f"  - if {r['if']}: {r['then']}" for r in d["rules"]]
    lines += ["", "Never:"] + [f"  - {n}" for n in d["never"]]
    lines += ["", d["json_flag"]]
    return "\n".join(lines)
