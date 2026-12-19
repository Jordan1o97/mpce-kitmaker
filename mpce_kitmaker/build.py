"""Turn a scanned sample pack into an MPC expansion of MPCe kits.

Kit types (each in its own folder, named the way Akai names its MPCe content):

  MPCe Drum Kits     16 drum pads; every pad gets a random recipe for its sound's role.
  MPCe Melodic Kits  melodic one-shots, up to 4 per pad blended by X/Y (like Akai's Chords).
  MPCe Instruments   one bass / pad sound played up a scale across 16 pads (like Akai's Sub
                     Bass and Exploratory Textures), with that set's X/Y tone shaping.
  MPCe Loop Kits     up to 4 loops: whole (warped) loops on the bottom row, and each of the
                     first three loops chopped into 16 slices, 4 per pad, picked by X/Y.
"""

import random
import re
import shutil
import subprocess
import tempfile
import wave
from array import array
from dataclasses import dataclass, field
from pathlib import Path
from xml.sax.saxutils import escape

from . import audio
from .cover import convert_image, draw_cover, find_pack_image
from .library import Library
from .scan import CATEGORIES, MELODIC_LABELS, MELODIC_ORDER, NOTE_NAMES
from .template import SampleRef, build_track, fill_recipe, save_xtd, sounds_needed
from .vendor import make_xpn

# Drum kit: 16 pads, bank A. Pad 0 is A01 (bottom-left). (category, fallback categories)
PAD_LAYOUT = [
    ("kick", []),            ("kick", []),            ("snare", []),          ("clap", ["snare"]),
    ("hat_closed", ["shaker", "perc"]), ("hat_closed", ["shaker", "perc"]),      ("hat_open", ["cymbal", "hat_closed"]),
    ("rim", ["perc"]),
    ("perc", []),            ("perc", []),            ("shaker", ["perc"]),   ("tom", ["perc"]),
    ("cymbal", ["hat_open"]), ("808", ["kick"]),      ("fx", ["vox", "perc"]),
    ("vox", ["fx", "perc"]),
]
# Recipe roles to fall back on when the library has none for a drum role.
RECIPE_FALLBACKS = {
    "kick": ["808", "tom"], "snare": ["clap", "rim"], "clap": ["snare"], "hat_closed": ["hat_open", "shaker"],
    "hat_open": ["cymbal", "hat_closed"], "rim": ["perc", "snare"], "perc": ["tom", "shaker"],
    "shaker": ["perc", "hat_closed"], "tom": ["perc", "kick"], "cymbal": ["hat_open"],
    "808": ["bass", "kick"], "fx": ["perc", "vox"], "vox": ["vocal", "fx", "perc"],
    "vocal": ["vox", "keys", "fx"],
}
MELODIC_RECIPE_FALLBACKS = ["vocal", "vox", "keys", "synth", "guitar", "orchestral", "melodic", "texture", "bell"]
# What each --mode builds. presets = 16-pad MPCe kits (blends + tuned instruments);
# groups = every sound of a type in one kit (up to 128 pads, banks A-H).
MODES = {"full": ("preset", "instrument", "group"), "presets": ("preset", "instrument"),
         "groups": ("group",)}
EXTRA_TYPES = ("drum", "melodic", "loop")  # older single-type 16-pad kits, add with --add
HAT_MUTE_GROUP = 1
MINOR_LADDER = [0, 2, 3, 5, 7, 8, 10, 12, 14, 15, 17, 19, 20, 22, 24, 26]
MAJOR_LADDER = [0, 2, 4, 5, 7, 9, 11, 12, 14, 16, 17, 19, 21, 23, 24, 26]
GENRES = ["Chilled Trap", "Trap", "Drill", "Phonk", "HipHop", "Hip Hop", "BoomBap", "Boom Bap",
          "Lofi", "Lo-Fi", "RnB", "R&B", "NeoSoul", "Neo Soul", "Soul", "House", "Deep House",
          "Tech House", "Techno", "DnB", "Drum & Bass", "Jungle", "Garage", "UK Garage", "Grime",
          "Afrobeats", "Afro", "Amapiano", "Reggaeton", "Dancehall", "Pop", "EDM", "Dubstep",
          "Ambient", "Jazz", "Funk", "Disco", "Gospel", "Rock", "Cinematic", "Future Bass",
          "Electronica", "Breakbeat", "Footwork", "Jersey"]


class BuildError(Exception):
    pass


@dataclass
class Options:
    title: str
    manufacturer: str = "MPCe Kitmaker"
    identifier: str = ""
    version: str = "1.0.0"
    description: str = ""
    genre: str = ""
    max_kits: int = 24
    max_voices: int = 8
    max_instruments: int = 12
    instrument_sources: str = "auto"  # auto | all | none
    mode: str = "full"
    add: tuple = ()      # extra kit types from EXTRA_TYPES
    skip: tuple = ()     # kit types to leave out
    max_loop_kits: int = 64
    loop_slices: int = 16
    fx: bool = True
    oneshots: bool = True
    previews: bool = True
    trim: bool = True
    cover: str = ""
    seed: object = None
    preview_bpm: float = 92.0


@dataclass
class PadPlan:
    label: str
    colour: int
    recipe: dict
    hits: list = field(default_factory=list)  # Hit objects, one per recipe voice
    loop: object = None        # Hit for loop pads
    loop_slices: list = None   # slice indexes into the shared loop file (None = whole loop)
    extra_tune: int = 0
    mute_group: int = None
    mono: bool = None


@dataclass
class KitPlan:
    kind: str          # preset | group | instrument | drum | melodic | loop
    name: str
    folder: str
    skeleton_type: str
    pads: dict = field(default_factory=dict)
    key: tuple = None
    bpm: float = None


@dataclass
class BuildReport:
    folder: Path = None
    kits: list = field(default_factory=list)  # (folder/name, kind, pads)
    counts: dict = field(default_factory=dict)
    reused: set = field(default_factory=set)
    oneshots: int = 0
    loops_copied: int = 0
    cover_source: str = ""
    errors: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    notes: list = field(default_factory=list)


# ------------------------------------------------------------------------------- naming

def clean_name(text, limit=40):
    text = text.replace("-", " ").replace("_", " ")
    text = re.sub(r"[^A-Za-z0-9 &'.()!#]", "", text)
    text = re.sub(r"\s+", " ", text).strip(" .")
    return text[:limit].strip() or "Pack"


def slug(text):
    return re.sub(r"[^a-z0-9]", "", text.lower()) or "pack"


def default_identifier(manufacturer, title):
    return f"personal.{slug(manufacturer)}.{slug(title)}"


def normalise_version(v):
    parts = [p for p in re.split(r"[.\s]", v.strip()) if p]
    if not parts or not all(p.isdigit() for p in parts) or len(parts) > 4:
        raise BuildError(f"version must look like 1.0.0 or 1.0.0.0 (got {v!r})")
    return ".".join(parts + ["0"] * (4 - len(parts)))


def detect_genre(title):
    low = " " + re.sub(r"[^a-z0-9& ]", " ", title.lower()) + " "
    for g in GENRES:
        if f" {g.lower()} " in low:
            return g.replace(" ", "").replace("-", "").replace("&", "n")
    return ""


def key_text(key):
    if not key:
        return None
    return f"{key[0]} {'Natural Minor' if key[1] else 'Major'}"


def key_short(key):
    return f"{key[0]}{'m' if key[1] else ''}" if key else ""


def prefixed(genre, kind_tag, rest):
    return f"{genre}-{kind_tag}-MPCe-{rest}" if genre else f"{kind_tag}-MPCe-{rest}"


# ------------------------------------------------------------------------------ planning

def _draw(pool, cursor, n, reused, src):
    out = []
    for _ in range(n):
        i = cursor[src] % len(pool)
        if cursor[src] >= len(pool):
            reused.add(src)
        out.append(pool[i])
        cursor[src] += 1
    return out


def plan_drum_kits(scan_result, lib: Library, rng, opts, pack, genre):
    pools = {c: list(v) for c, v in scan_result.hits.items() if v}
    if not pools:
        return [], set()
    sources = {}
    for pad, (cat, fallbacks) in enumerate(PAD_LAYOUT):
        src = next((c for c in [cat] + fallbacks if pools.get(c)), None)
        if src:
            sources[pad] = (cat, src)
    own = {s for c, s in sources.values() if c == s}
    cursor = {s: 0 for s in pools}
    reused, kits = set(), []
    while len(kits) < opts.max_kits:
        k = len(kits) + 1
        kit = KitPlan("drum", prefixed(genre, "Kit", f"{pack} {k:02d}"), "MPCe Drum Kits", "drum")
        # a category's own pads draw first; fallback pads borrow afterwards
        for pad in sorted(sources, key=lambda p: (sources[p][0] != sources[p][1], p)):
            cat, src = sources[pad]
            recipe = lib.pick(rng, src, RECIPE_FALLBACKS.get(src, ()), max_voices=opts.max_voices)
            if recipe is None:
                continue
            n = min(sounds_needed(recipe), 16, len(pools[src]))  # never the same hit twice on a pad
            if cat == src or src not in own:
                hits = _draw(pools[src], cursor, n, reused, src)
            else:
                start = cursor[src] + pad
                hits = [pools[src][(start + i) % len(pools[src])] for i in range(n)]
            is_hat = src in ("hat_closed", "hat_open")
            kit.pads[pad] = PadPlan(CATEGORIES[src][0], lib.colour(src), recipe, hits,
                                    mute_group=HAT_MUTE_GROUP if is_hat else None,
                                    mono=True if is_hat else None)
        kits.append(kit)
        # stop once most categories have been used up (the rest stay in One Shots)
        if sum(cursor[s] >= len(pools[s]) for s in own) >= max(1, -(-len(own) * 3 // 5)):
            break
    reused = {s for s in reused if cursor[s] > 2 * len(pools[s])}  # each sound used 3+ times
    return kits, reused


def plan_melodic_kits(scan_result, lib, rng, opts, pack, genre):
    groups = [(r, scan_result.melodic[r]) for r in MELODIC_ORDER if scan_result.melodic[r]]
    small = [h for r, hs in groups if len(hs) < 8 for h in hs]
    groups = [(r, hs) for r, hs in groups if len(hs) >= 8]
    if small:
        groups.append(("melodic", small))
    kits = []
    for role, hits in groups:
        label = MELODIC_LABELS[role]
        for k, start in enumerate(range(0, min(len(hits), 64 * opts.max_kits), 64)):
            chunk = hits[start:start + 64]
            kit = KitPlan("melodic", prefixed(genre, label, f"{pack} {k + 1:02d}"), "MPCe Melodic Kits",
                          "chords")
            npads = min(16, len(chunk))
            spread = len(chunk) >= npads * 2  # enough sounds for each pad to have its own set
            for pad in range(npads):
                recipe = lib.pick(rng, role, MELODIC_RECIPE_FALLBACKS, max_voices=4,
                                  kit_types=("drum", "chords"), generic_chance=0.1)
                if recipe is None:
                    break
                n = min(recipe["voices"], 4, len(chunk))
                if spread:
                    per = max(1, len(chunk) // npads)
                    idx = [pad * per + (v % per) if v < per else (pad * per + v) % len(chunk)
                           for v in range(n)]
                else:  # few sounds: pad i leads with sound i, X/Y blends in its neighbours
                    idx = [(pad + v) % len(chunk) for v in range(n)]
                kit.pads[pad] = PadPlan(label, lib.colour(role), recipe, [chunk[i] for i in idx])
            kits.append(kit)
    return kits


def plan_instrument_kits(scan_result, lib, rng, opts, genre):
    if opts.instrument_sources == "none":
        return []
    cands = [("sub", h) for h in scan_result.melodic["bass"]]
    # a couple of 808s become tuned 808 instruments; the rest stay drum one-shots
    cands += [("sub", h) for h in scan_result.hits.get("808", [])[:2]]
    for h in scan_result.melodic["texture"]:
        cands.append(("texture", h))
    if opts.instrument_sources == "all":
        for r in MELODIC_ORDER:
            if r not in ("bass", "texture"):
                cands.extend(("texture", h) for h in scan_result.melodic[r])
    kits, used_names = [], set()
    for set_type, hit in cands[:opts.max_instruments]:
        sets = lib.instrument_sets(set_type) or lib.instrument_sets("sub") or lib.instrument_sets("texture")
        if not sets:
            break
        recipes = rng.choice(sets)
        minor = hit.key[1] if hit.key else True
        ladder = MINOR_LADDER if minor else MAJOR_LADDER
        tuned = any(t != 0 for r in recipes for t in r["coarse_tunes"])
        base = clean_name(hit.name or hit.path.stem, 30)
        if hit.key:
            name = prefixed(genre, "Sub" if set_type == "sub" else "Pad", base)
        else:
            name = prefixed(genre, "Sub" if set_type == "sub" else "Pad", f"{base} {'Cm' if minor else 'C'}")
        while name in used_names:
            name += " 2"
        used_names.add(name)
        kit = KitPlan("instrument", name, "MPCe Instruments", set_type, key=hit.key)
        label = "808" if hit.category == "808" else MELODIC_LABELS.get(hit.category, "Inst")
        for pad, recipe in enumerate(recipes[:16]):
            kit.pads[pad] = PadPlan(f"{label} {pad + 1}", lib.colour(hit.category),
                                    recipe, [hit], extra_tune=0 if tuned else ladder[pad])
        kits.append(kit)
    return kits


def plan_loop_kits(scan_result, lib, rng, opts, pack, genre):
    loops = sorted(scan_result.loops, key=lambda h: (h.bpm or 0, h.rel.lower()))
    whole = lib.by_role.get("loop")
    sliced = lib.by_role.get("loopslice")
    if not loops or not (whole or sliced):
        return []
    kits, per = [], opts.loop_slices // 4
    by_bpm = {}
    for h in loops:  # never mix tempos in one kit
        by_bpm.setdefault(int(h.bpm) if h.bpm else 0, []).append(h)
    groups = [g[i:i + 4] for _, g in sorted(by_bpm.items()) for i in range(0, len(g), 4)]
    for k, group in enumerate(groups[:opts.max_loop_kits]):
        k *= 4
        bpms = sorted({int(h.bpm) for h in group if h.bpm})
        bpm = bpms[0] if len(bpms) == 1 else None
        tag = f" {bpms[0]}" if len(bpms) == 1 else (f" {bpms[0]}-{bpms[-1]}" if bpms else "")
        name = prefixed(genre, "Loop", f"{pack} {k // 4 + 1:02d}{tag}")
        kit = KitPlan("loop", name, "MPCe Loop Kits", "drum", bpm=bpm)
        for i, h in enumerate(group):
            if whole:
                r = lib.pick(rng, "loop", (), generic_chance=0)
                kit.pads[i] = PadPlan(f"Loop {i + 1}", lib.colour("loop"), r, loop=h)
        for i, h in enumerate(group[:3]):
            for j in range(4):
                r = lib.pick(rng, "loopslice", ("keys",), max_voices=per, generic_chance=0)
                if r is None:
                    break
                first = j * per
                kit.pads[4 + i * 4 + j] = PadPlan(f"Loop {i + 1} Slices {j + 1}", lib.colour("loopslice"), r,
                                                  loop=h, loop_slices=list(range(first, first + per)))
        kits.append(kit)
    return kits


def kit_types(opts):
    if opts.mode not in MODES:
        raise BuildError(f"mode must be one of {', '.join(MODES)}")
    return tuple(t for t in MODES[opts.mode] + tuple(opts.add) if t not in opts.skip)


# ---- presets: 16-pad MPCe kits blending drums, one-shots and loops

# Bank A, pad 0 = A01 bottom-left. Rows 1-2 drums, row 3 melodic one-shots, row 4 loops.
PRESET_DRUMS = [
    ("kick", []), ("snare", ["clap", "rim"]), ("clap", ["snare", "rim"]),
    ("hat_closed", ["hat_open", "shaker", "perc"]),
    ("perc", ["tom", "shaker", "rim"]), ("hat_open", ["cymbal", "hat_closed", "shaker"]),
    ("808", ["@bass", "kick"]), ("fx", ["vox", "perc", "cymbal"]),
]
PRESET_DRUM_FILL = [("tom", ["perc", "rim"]), ("cymbal", ["hat_open", "fx"]), ("rim", ["perc", "snare"]),
                    ("shaker", ["perc", "hat_closed"]), ("kick", []), ("snare", ["clap"]),
                    ("perc", ["tom"]), ("vox", ["fx", "perc"])]
MELODIC_ROW_ORDER = ["keys", "synth", "texture", "vocal", "guitar", "orchestral", "bell", "melodic",
                     "bass"]


def _same_key(a, b):
    return a is not None and b is not None and a[0] == b[0] and a[1] == b[1]


def _song_themes(scan_result):
    """Loop groups that belong together: melodic loops by (BPM, key), plus drum loops at that BPM."""
    melodic, drums = {}, {}
    for h in scan_result.loops:
        bpm = int(h.bpm) if h.bpm else 0
        if h.category in CATEGORIES or h.category == "loop":
            drums.setdefault(bpm, []).append(h)
        else:
            melodic.setdefault((bpm, h.key), []).append(h)
    themes = [{"bpm": b, "key": k, "melodic": hs, "drums": drums.get(b, [])}
              for (b, k), hs in sorted(melodic.items(), key=lambda kv: (kv[0][0], str(kv[0][1])))]
    used_bpms = {t["bpm"] for t in themes}
    themes += [{"bpm": b, "key": None, "melodic": [], "drums": hs}
               for b, hs in sorted(drums.items()) if b not in used_bpms]
    return themes


def plan_preset_kits(scan_result, lib, rng, opts, pack, genre):
    pools = {c: list(v) for c, v in scan_result.hits.items() if v}
    mel = {r: list(v) for r, v in scan_result.melodic.items() if v}
    themes = _song_themes(scan_result)
    n_drums = sum(len(v) for v in pools.values())
    n_mel = sum(len(v) for v in mel.values())
    if not (n_drums or n_mel or themes):
        return []
    n = max(1, len(themes), -(-n_drums // 12), -(-n_mel // 8))
    n = min(n, max(opts.max_kits, min(len(themes), 64)))  # one preset per song, at least
    cursor = {k: 0 for k in list(pools) + ["@" + r for r in mel]}
    reused, kits, names = set(), [], set()

    def source(cat, fallbacks):
        for c in [cat] + fallbacks:
            if c.startswith("@") and mel.get(c[1:]):
                return c
            if pools.get(c):
                return c
        return None

    def take(src, count):
        pool = mel[src[1:]] if src.startswith("@") else pools[src]
        return _draw(pool, cursor, min(count, len(pool)), reused, src)

    def drum_pad(kit, pad, cat, fallbacks):
        src = source(cat, fallbacks)
        if not src:
            return False
        role = src[1:] if src.startswith("@") else src
        recipe = lib.pick(rng, role, RECIPE_FALLBACKS.get(role, MELODIC_RECIPE_FALLBACKS),
                          max_voices=4)
        if recipe is None:
            return False
        hits = take(src, sounds_needed(recipe))
        is_hat = role in ("hat_closed", "hat_open")
        label = CATEGORIES[role][0] if role in CATEGORIES else MELODIC_LABELS.get(role, role)
        kit.pads[pad] = PadPlan(label, lib.colour(role), recipe, hits,
                                mute_group=HAT_MUTE_GROUP if is_hat else None,
                                mono=True if is_hat else None)
        return True

    for k in range(n):
        theme = themes[k % len(themes)] if themes else None
        key = theme["key"] if theme else None
        bpm = theme["bpm"] if theme else None
        tag = " ".join(x for x in (str(bpm) if bpm else "", key_short(key)) if x)
        base = f"{pack} {k + 1:02d}" + (f" {tag}" if tag else "")
        kit = KitPlan("preset", prefixed(genre, "Kit", base), "MPCe Kits", "drum",
                      key=key, bpm=float(bpm) if bpm else None)
        for pad, (cat, fb) in enumerate(PRESET_DRUMS):
            drum_pad(kit, pad, cat, fb)

        # row 3: one melodic sound per family, matching the theme's key when possible
        fams = [r for r in MELODIC_ROW_ORDER if mel.get(r)]
        rng.shuffle(fams)
        fams.sort(key=lambda r: MELODIC_ROW_ORDER.index(r) if r != "bass" else 99)
        for slot in range(4):
            pad = 8 + slot
            if not fams:
                drum_pad(kit, pad, *PRESET_DRUM_FILL[slot])
                continue
            role = fams[slot % len(fams)]
            pool = mel[role]
            keyed = [h for h in pool if _same_key(h.key, key)]
            recipe = lib.pick(rng, role, MELODIC_RECIPE_FALLBACKS, max_voices=4,
                              kit_types=("drum", "chords"), generic_chance=0.1)
            if recipe is None:
                continue
            want = min(recipe["voices"], 4)
            if keyed:
                start = cursor["@" + role]
                hits = [keyed[(start + i) % len(keyed)] for i in range(min(want, len(keyed)))]
                cursor["@" + role] += len(hits)
            else:
                hits = take("@" + role, want)
            kit.pads[pad] = PadPlan(MELODIC_LABELS[role], lib.colour(role), recipe, hits)

        # row 4: the theme's loops - two whole loops, then two X/Y slice pads of the first
        loops = (theme["melodic"] + theme["drums"]) if theme else []
        if loops and lib.by_role.get("loop"):
            first = theme["melodic"][(k // max(1, len(themes))) % len(theme["melodic"])] \
                if theme["melodic"] else loops[0]
            second = (theme["drums"] or [h for h in loops if h is not first] or [first])[
                (k // max(1, len(themes))) % len(theme["drums"] or [h for h in loops if h is not first] or [first])]
            for pad, h in ((12, first), (13, second)):
                r = lib.pick(rng, "loop", (), generic_chance=0)
                role = "loop" if h.category in CATEGORIES or h.category == "loop" else h.category
                kit.pads[pad] = PadPlan(f"Loop {clean_name(h.name, 20)}", lib.colour("loop"), r, loop=h)
            per = opts.loop_slices // 4
            for pad, startslice in ((14, 0), (15, per * 2)):
                r = lib.pick(rng, "loopslice", ("keys",), max_voices=per, generic_chance=0)
                if r is not None:
                    kit.pads[pad] = PadPlan(f"Slices {clean_name(first.name, 16)}", lib.colour("loopslice"), r,
                                            loop=first, loop_slices=list(range(startslice, startslice + per)))
        else:
            for slot in range(4):
                drum_pad(kit, 12 + slot, *PRESET_DRUM_FILL[4 + slot])
        if kit.pads:
            while kit.name in names:
                kit.name += " B"
            names.add(kit.name)
            kits.append(kit)
    return kits


# ---- groups: every sound of a type in one kit (128 pads = banks A-H)

def plan_group_kits(scan_result, lib, rng, opts, pack, genre, per_kit=128):
    drum_hits = [h for c in CATEGORIES for h in scan_result.hits.get(c, [])]
    vocals = scan_result.melodic.get("vocal", [])
    oneshots = [h for r in MELODIC_ROW_ORDER if r != "vocal" for h in scan_result.melodic.get(r, [])]
    drum_loops, mel_loops, vocal_loops = [], [], []
    for h in sorted(scan_result.loops, key=lambda h: (h.bpm or 0, str(h.key), h.name.lower())):
        if h.category == "vocal":
            vocal_loops.append(h)
        elif h.category in CATEGORIES and h.category != "fx" or h.category == "loop":
            drum_loops.append(h)
        else:
            mel_loops.append(h)
    groups = [("Drums", drum_hits, False), ("One Shots", oneshots, False), ("Vocals", vocals, False),
              ("Drum Loops", drum_loops, True), ("Melodic Loops", mel_loops, True),
              ("Vocal Loops", vocal_loops, True)]
    kits = []
    for label, hits, is_loop in groups:
        chunks = [hits[i:i + per_kit] for i in range(0, len(hits), per_kit)]
        for ci, chunk in enumerate(chunks):
            name = f"{pack} All {label}" + (f" {ci + 1}" if len(chunks) > 1 else "")
            kit = KitPlan("group", prefixed(genre, "Group", name), "MPCe Groups", "drum")
            for pad, h in enumerate(chunk):
                if is_loop:
                    r = lib.pick(rng, "loop", (), generic_chance=0)
                    if r:
                        kit.pads[pad] = PadPlan(clean_name(h.name, 24), lib.colour("loop"), r, loop=h)
                    continue
                role = h.category
                r = lib.pick(rng, role, RECIPE_FALLBACKS.get(role, MELODIC_RECIPE_FALLBACKS),
                             max_voices=1, generic_chance=0.05)
                if r is None:
                    continue
                is_hat = role in ("hat_closed", "hat_open")
                kit.pads[pad] = PadPlan(clean_name(h.name, 24), lib.colour(role), r, [h],
                                        mute_group=HAT_MUTE_GROUP if is_hat else None,
                                        mono=True if is_hat else None)
            if kit.pads:
                kits.append(kit)
    return kits


# ------------------------------------------------------------------------------- writing

class _Decoder:
    def __init__(self, trim):
        self.trim = trim
        self.cache = {}

    def get(self, hit, trim=None):
        trim = self.trim if trim is None else trim
        key = (str(hit.path), trim)
        if key not in self.cache:
            pcm = audio.decode(hit.path)
            if trim:
                pcm = audio.trim_silence(pcm)
            if audio.frames_of(pcm) < 32:
                raise audio.AudioError(f"{hit.rel} is empty after decoding")
            self.cache[key] = pcm
        return self.cache[key]


def _sample_name(kit_short, label, used):
    base = clean_name(f"{kit_short} {label}", 60)
    name, i = base, 2
    while name.lower() in used:
        name, i = f"{base} {i}", i + 1
    used.add(name.lower())
    return name


def write_kit(kit, lib, rng, decoder, kits_dir, opts, log):
    """Write one kit's track file and samples. Returns {pad: first voice pcm} for previews."""
    data_dir = kits_dir / f"{kit.name}_[TrackData]"
    data_dir.mkdir(parents=True)
    short = kit.name.split("-MPCe-", 1)[-1]
    used, samples, pads, colours, first = set(), [], {}, {}, {}
    loop_files = {}

    def loop_file(hit):
        if str(hit.path) not in loop_files:
            pcm = decoder.get(hit, trim=False)
            name = _sample_name("", clean_name(hit.name or hit.path.stem, 50), used)
            frames = audio.write_loop_wav(data_dir / f"{name}.wav", pcm, opts.loop_slices,
                                          tempo=hit.bpm, key=_atem_key(hit.key))
            loop_files[str(hit.path)] = (name, frames, pcm)
            samples.append((name, hit.bpm, key_text(hit.key)))
        return loop_files[str(hit.path)]

    shared = {}  # melodic kits: every sound once, in one sliced file, like Akai's chord kits
    if kit.kind == "melodic":
        order = []
        for plan in kit.pads.values():
            for h in plan.hits:
                if str(h.path) not in shared:
                    shared[str(h.path)] = len(order)
                    order.append(h)
        pcms = []
        for h in order:
            pcms.append(decoder.get(h, trim=False))
        shared_name = _sample_name(short, kit.pads[min(kit.pads)].label, used)
        shared_frames = audio.write_sliced_wav(data_dir / f"{shared_name}.wav", pcms,
                                               key=_atem_key(order[0].key) or ("C", "Chromatic"))
        samples.append((shared_name, None, key_text(order[0].key)))
        shared_pcm = dict(zip(shared, pcms))

    for pad, plan in sorted(kit.pads.items()):
        try:
            if shared:
                n = len(shared)
                refs = [SampleRef(shared_name, shared_frames, shared[str(h.path)] if n > 1 else 129, n)
                        for h in plan.hits]
                pads[pad] = fill_recipe(plan.recipe, refs, warp=False)
                colours[pad] = plan.colour
                first[pad] = shared_pcm[str(plan.hits[0].path)]
                continue
            if plan.loop is not None:
                name, frames, pcm = loop_file(plan.loop)
                if plan.loop_slices is None:
                    refs = [SampleRef(name, frames, 129, opts.loop_slices)]
                    tempo = plan.loop.bpm
                    warp = bool(plan.loop.bpm)
                    first[pad] = pcm
                else:
                    refs = [SampleRef(name, frames, s, opts.loop_slices) for s in plan.loop_slices]
                    tempo, warp = plan.loop.bpm, False
                    a = plan.loop_slices[0] * frames // opts.loop_slices
                    first[pad] = pcm[a * audio.FRAME_BYTES:(a + frames // opts.loop_slices) * audio.FRAME_BYTES]
                inst = fill_recipe(plan.recipe, refs, tempo=tempo, warp=warp)
            else:
                pcms = []
                for h in plan.hits:
                    try:
                        pcms.append(decoder.get(h, trim=None if h.kind == "drum" else False))
                    except audio.AudioError as e:
                        log(f"    skipping {h.rel}: {e}")
                if not pcms:
                    continue
                if kit.kind == "instrument" and pad > 0:
                    name = pads_first_name  # every pad of an instrument kit shares one sample
                    frames = pads_first_frames
                else:
                    name = _sample_name(short, plan.label, used)
                    frames = audio.write_sliced_wav(data_dir / f"{name}.wav", pcms,
                                                    key=_atem_key(plan.hits[0].key) or ("C", "Chromatic"))
                    samples.append((name, None, key_text(plan.hits[0].key)))
                    if kit.kind == "instrument":
                        pads_first_name, pads_first_frames = name, frames
                if len(pcms) == 1:
                    refs = [SampleRef(name, frames, 129, 0)]
                else:
                    refs = [SampleRef(name, frames, i, len(pcms)) for i in range(len(pcms))]
                # one-shots never warp, whatever the recipe's source pad did
                inst = fill_recipe(plan.recipe, refs, extra_tune=plan.extra_tune, warp=False,
                                   mute_group=plan.mute_group, mono=plan.mono)
                first[pad] = pcms[0]
            pads[pad] = inst
            colours[pad] = plan.colour
        except audio.AudioError as e:
            log(f"    pad {pad + 1}: {e}")
    if not pads:
        shutil.rmtree(data_dir)
        return None
    skeleton = lib.skeleton(rng, kit.skeleton_type)
    track = build_track(skeleton, kit.name, pads, samples, colours, fx_enabled=opts.fx)
    save_xtd(kits_dir / f"{kit.name}.xtd", skeleton["header"], track)
    return first


def _atem_key(key):
    if not key:
        return None
    return (key[0], "Natural Minor" if key[1] else "Major")


# ------------------------------------------------------------------------------- previews

def _groove(pads, steps_per_bar=16, bars=2):
    ev = []

    def add(step, pad, gain=1.0):
        if pad in pads:
            ev.append((step, pad, gain))

    for bar in range(bars):
        o = bar * steps_per_bar
        for s in (0, 10) if bar == 0 else (0, 7, 10):
            add(o + s, 0)
        add(o + 4, 2)
        add(o + 12, 2)
        if bar == 1:
            add(o + 12, 3, 0.8)
        for s in range(0, 16, 2):
            add(o + s, 4, 0.55 if s % 4 else 0.7)
        add(o + 6, 8, 0.6)
        add(o + 3, 10, 0.4)
        add(o + 11, 10, 0.4)
    add(14 + steps_per_bar, 6, 0.6)
    add(11 + steps_per_bar, 9, 0.6)
    add(0, 12, 0.5)
    return ev


def render_preview(dest_mp3, pad_pcm, kind, bpm):
    """A short audition: a groove for drum kits, a walk across the pads otherwise."""
    if not pad_pcm:
        return False
    step = 60.0 / bpm / 4
    max_len = int(audio.RATE * 1.5)
    if kind == "drum":
        events = _groove(set(pad_pcm))
        if len({p for _, p, _ in events}) < 2:
            events = [(i * 2, p, 0.9) for i, p in enumerate(sorted(pad_pcm))]
    elif kind == "preset":
        # the drum groove, remapped to the preset layout, with the first melodic pad on top
        remap = {0: 0, 2: 1, 3: 2, 4: 3, 6: 5, 8: 4, 9: 4, 10: 4}
        events = [(s, remap[p], g) for s, p, g in _groove(set(range(16)))
                  if p in remap and remap[p] in pad_pcm]
        for p in (8, 9, 10, 11):
            if p in pad_pcm:
                events.append((0, p, 0.45))
                break
        if len({p for _, p, _ in events}) < 2:
            events = [(i * 2, p, 0.9) for i, p in enumerate(sorted(pad_pcm)[:8])]
    elif kind == "loop":
        first = min(pad_pcm)
        events, max_len = [(0, first, 0.9)], int(audio.RATE * 6)
    else:
        events = [(i * 3, p, 0.8) for i, p in enumerate(sorted(pad_pcm)[:8])]
        max_len = int(audio.RATE * 1.2)
    last = max(s for s, _, _ in events)
    total = int((last * step) * audio.RATE) + max_len + audio.RATE // 10
    mix = array("i", bytes(4 * total * 2))
    samples = {p: audio.s24_to_s16(pcm[:max_len * audio.FRAME_BYTES]) for p, pcm in pad_pcm.items()}
    for s, pad, gain in events:
        src = samples[pad]
        start = int(s * step * audio.RATE) * 2
        g = int(gain * 0.6 * 1024)
        end = min(len(mix), start + len(src))
        for i in range(start, end):
            mix[i] += (src[i - start] * g) >> 10
    out = array("h", (max(-32768, min(32767, v)) for v in mix))
    with tempfile.TemporaryDirectory() as td:
        wav_path = Path(td) / "p.wav"
        with wave.open(str(wav_path), "wb") as w:
            w.setnchannels(2)
            w.setsampwidth(2)
            w.setframerate(audio.RATE)
            w.writeframes(out.tobytes())
        proc = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", str(wav_path),
                               "-codec:a", "libmp3lame", "-b:a", "160k", str(dest_mp3)],
                              capture_output=True)
    return proc.returncode == 0


# --------------------------------------------------------------------------------- build

def write_manifest(folder, opts, identifier, image_name):
    desc = opts.description or f"MPCe kits built from {opts.title}."
    xml = ('<?xml version="1.0" encoding="UTF-8"?>\n\n'
           '<expansion version="2.0.0.0">\n'
           f"  <identifier>{escape(identifier)}</identifier>\n"
           f"  <title>{escape(opts.title)}</title>\n"
           f"  <manufacturer>{escape(opts.manufacturer)}</manufacturer>\n"
           f"  <version>{normalise_version(opts.version)}</version>\n"
           "  <type>drum</type>\n"
           "  <priority>50</priority>\n"
           f"  <img>{escape(image_name)}</img>\n"
           f"  <description>{escape(desc)}</description>\n"
           "  <separator>-</separator>\n"
           "</expansion>\n")
    (folder / "Expansion.xml").write_text(xml, encoding="utf-8")


def plan(scan_result, lib, opts):
    """All kits for a pack, without writing anything."""
    pack = clean_name(opts.title, 28)
    genre = opts.genre if opts.genre is not None else ""
    genre = clean_name(genre, 20).replace(" ", "") if genre else detect_genre(opts.title)
    rng = random.Random(opts.seed if opts.seed is not None else (opts.identifier or opts.title))
    kits, reused = [], set()
    types = kit_types(opts)
    if "preset" in types:
        kits += plan_preset_kits(scan_result, lib, rng, opts, pack, genre)
    if "group" in types:
        kits += plan_group_kits(scan_result, lib, rng, opts, pack, genre)
    if "drum" in types:
        k, reused = plan_drum_kits(scan_result, lib, rng, opts, pack, genre)
        kits += k
    if "melodic" in types:
        kits += plan_melodic_kits(scan_result, lib, rng, opts, pack, genre)
    if "instrument" in types:
        kits += plan_instrument_kits(scan_result, lib, rng, opts, genre)
    if "loop" in types:
        kits += plan_loop_kits(scan_result, lib, rng, opts, pack, genre)
    return kits, reused, rng


def build(pack_dir, scan_result, lib: Library, out_dir, opts: Options, force=False, log=print):
    pack_dir = Path(pack_dir)
    pack = clean_name(opts.title, 28)
    identifier = opts.identifier or default_identifier(opts.manufacturer, opts.title)
    if not make_xpn.is_valid_identifier(identifier):
        raise BuildError(f"identifier {identifier!r} is invalid: it needs at least two dots, "
                         "and no leading/trailing or double dots")
    if not re.fullmatch(r"[A-Za-z0-9._-]+", identifier):
        raise BuildError("identifier may only use A-Z a-z 0-9 . - _")
    normalise_version(opts.version)
    opts.identifier = identifier

    kits, reused, rng = plan(scan_result, lib, opts)
    if not kits:
        raise BuildError("nothing to build: no drum hits, melodic one-shots or loops found")

    out_dir = Path(out_dir).expanduser()
    final = out_dir / identifier
    if final.exists() and not force:
        raise BuildError(f"{final} already exists (use --force to replace it)")
    out_dir.mkdir(parents=True, exist_ok=True)
    staging = out_dir / (identifier + ".partial")
    if staging.exists():
        shutil.rmtree(staging)
    work = staging / identifier
    work.mkdir(parents=True)

    report = BuildReport(reused=reused)
    decoder = _Decoder(opts.trim)
    try:
        for kit in kits:
            kits_dir = work / kit.folder
            kits_dir.mkdir(exist_ok=True)
            first = write_kit(kit, lib, rng, decoder, kits_dir, opts, log)
            if first is None:
                continue
            if opts.previews:
                prev = kits_dir / "[Previews]"
                prev.mkdir(exist_ok=True)
                render_preview(prev / f"{kit.name}.xtd.mp3", first, kit.kind,
                               kit.bpm or opts.preview_bpm)
            report.kits.append((kit.folder, kit.name, kit.kind, len(kit.pads)))
            report.counts[kit.kind] = report.counts.get(kit.kind, 0) + 1
            log(f"  {kit.folder}/{kit.name}: {len(kit.pads)} pads")

        if opts.oneshots:
            report.oneshots = _copy_oneshots(scan_result, work / "One Shots", pack, log)
            report.loops_copied = _copy_loops(scan_result, work / "Loops", pack, log)

        image_name = "Expansion.png"
        src = Path(opts.cover).expanduser() if opts.cover else find_pack_image(pack_dir)
        if src and convert_image(src, work / image_name):
            report.cover_source = str(src)
        else:
            draw_cover(work / image_name, opts.title)
            report.cover_source = "generated"
        write_manifest(work, opts, identifier, image_name)

        try:
            report.errors, report.warnings, report.notes = make_xpn.check(str(work))
        except ImportError as e:
            raise BuildError(f"this Python can't parse XML ({e}); run with a working Python, "
                             "e.g. MPCE_PYTHON=/usr/bin/python3 ./mpce-kitmaker ...")
        if report.errors:
            raise BuildError("expansion failed validation:\n  " + "\n  ".join(report.errors))
        if final.exists():
            shutil.rmtree(final)
        work.rename(final)
        shutil.rmtree(staging, ignore_errors=True)
        report.folder = final
        return report
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def _copy_oneshots(scan_result, root, pack, log):
    names, count = set(), 0
    groups = [(CATEGORIES[c][0], CATEGORIES[c][1], hs) for c, hs in scan_result.hits.items()]
    groups += [(MELODIC_LABELS[r], MELODIC_LABELS[r], hs) for r, hs in scan_result.melodic.items()]
    for label, tag, hits in groups:
        if not hits:
            continue
        d = root / label
        d.mkdir(parents=True, exist_ok=True)
        for h in hits:
            base = f"{tag}-{pack}-{clean_name(h.name or h.path.stem, 60)}"
            name, i = base, 2
            while name.lower() in names:
                name, i = f"{base} {i}", i + 1
            names.add(name.lower())
            try:
                audio.write_plain_wav(d / f"{name}.wav", audio.decode(h.path))
                count += 1
            except audio.AudioError as e:
                log(f"  skipping one-shot {h.rel}: {e}")
    return count


def _copy_loops(scan_result, root, pack, log):
    if not scan_result.loops:
        return 0
    root.mkdir(parents=True, exist_ok=True)
    names, count = set(), 0
    for h in scan_result.loops:
        name_text = h.name or h.path.stem
        bpm = f" {int(h.bpm)}" if h.bpm and str(int(h.bpm)) not in name_text else ""
        base = f"Loop-{pack}-{clean_name(name_text, 60)}{bpm}"
        name, i = base, 2
        while name.lower() in names:
            name, i = f"{base} {i}", i + 1
        names.add(name.lower())
        try:
            pcm = audio.decode(h.path)
            audio.write_loop_wav(root / f"{name}.wav", pcm, 16, tempo=h.bpm, key=_atem_key(h.key))
            count += 1
        except audio.AudioError as e:
            log(f"  skipping loop {h.rel}: {e}")
    return count


def package_xpn(folder, dest=None):
    folder = Path(folder)
    dest = Path(dest) if dest else folder.parent / (folder.name + ".xpn")
    if make_xpn.main([str(folder), str(dest)]) != 0:
        raise BuildError(".xpn packaging failed")
    return dest


def install(folder, drive):
    """Copy the expansion folder into <drive>/Expansions/ for standalone MPC."""
    drive = Path(drive).expanduser()
    if not drive.is_dir():
        raise BuildError(f"{drive} is not mounted / not a folder")
    target_root = drive / "Expansions"
    target_root.mkdir(exist_ok=True)
    target = target_root / Path(folder).name
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(folder, target)
    return target
