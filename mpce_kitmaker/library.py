"""The recipe library: MPCe pad setups learned from MPCe kits you own.

`learn` reads MPC 3 drum tracks (.xtd) from MPCe expansions (Akai's MPCe Expressive Kits,
third-party MPCe packs, Akai's empty MPCe templates...) and keeps every pad as a *recipe*: the
pad's complete settings - X/Y mod links, articulations, layer crossfade mode, per-layer tuning,
velocity and level, envelopes, filters, pad effects - with the samples taken out. Each recipe
is tagged with the role of the sound it was built for (kick, open hat, piano, sub, loop...).

At build time a random recipe for the right role is chosen for every pad and the pack's
samples are poured into its layers, so every kit gets a varied, hand-designed MPCe feel.

The library is stored locally (default ~/Music/MPC/library/recipes.json.gz) because it is
derived from other people's content. Never commit it.

Recipe "voices": the distinct sounds a recipe needs. Layers that shared one sample (and slice)
in the original share one voice, so an 808 tuned 0/+2/-2/+5 on four layers needs 1 voice,
four different open hats need 4, and a chord pad playing slices 4-7 of one file needs 4.
"""

import copy
import gzip
import hashlib
import json
import random
from pathlib import Path

from .scan import classify_words, melodic_role, tokens
from .template import load_xtd

DEFAULT_LIBRARY = Path.home() / "Music" / "MPC" / "library" / "recipes.json.gz"
DEFAULT_SOURCES = [Path.home() / "Music" / "MPC" / "packs", Path.home() / "Music" / "MPC" / "templates"]

# Kits that are known, documented behaviours (Akai's "MPCe Empty Template Kits"):
# name -> voices (sounds poured into layers 1..n)
EMPTY_TEMPLATES = {
    "4 samples xy": 4, "8 samples across": 8, "8 samples xy": 8, "lower 1-4 upper 5-8": 8,
    "center 1 edge 2": 2, "note repeats": 1, "x cutoff y reso lp filter": 1,
}

KIT_TYPES = ("drum", "chords", "texture", "sub")

# Akai's pad colours by sound type, as used across the MPCe Expressive Kits. `learn` replaces
# these with the most common colour per role in the kits it reads.
DEFAULT_COLOURS = {
    "kick": 0xFF0000, "snare": 0xE6FF00, "clap": 0xE6FF00, "rim": 0x229ED0,
    "hat_closed": 0xFF4400, "hat_open": 0xFF4400, "cymbal": 0xFF4400, "perc": 0x00AAFF,
    "shaker": 0x00AAFF, "tom": 0x229ED0, "808": 0x229ED0, "fx": 0xFF00FF, "vox": 0x0022FF,
    "vocal": 0x0022FF, "bass": 0x11FF00, "keys": 0x00F7FF, "synth": 0xECEC24,
    "texture": 0x5200FF, "guitar": 0xA000FF, "orchestral": 0xFF0077, "bell": 0xA000FF,
    "melodic": 0xA000FF, "loop": 0xA000FF, "loopslice": 0xB200FF, "generic": 0x00AAFF,
}
POSITION_SOURCES = (29, 30, 31, 41, 42, 43)  # pad X, Y, centre distance + other MPCe surface sources


class LibraryError(Exception):
    pass


def _layers_with_samples(inst):
    return [l for l in inst.get("layersv", []) if l.get("sampleName")]


def recipe_role(sample_name):
    """Role of the sound a pad was built for, from its sample's name.

    Akai names samples '<Genre>-<Type>-<Name>'; the type part is the strongest hint.
    """
    parts = sample_name.split("-")
    type_part = parts[1] if len(parts) >= 3 else sample_name
    type_words = tokens(type_part)
    all_words = tokens(sample_name)
    if set(all_words) & {"loop", "loops", "lp"} or any(w.startswith("lp") and len(w) > 3
                                                       for w in tokens(parts[-1])):
        return "loop"
    if set(type_words) & {"808"}:
        return "808"
    mel = melodic_role(type_words)
    if mel:
        return mel
    drum = classify_words(all_words) or classify_words(type_words)
    if drum == "hat_closed" and set(all_words) & {"open", "opn"}:
        drum = "hat_open"
    if drum:
        return drum
    mel = melodic_role(all_words)
    return mel or "perc"


def kit_type_of(name):
    n = name.lower()
    if "-sub-" in n or n.startswith("sub-"):
        return "sub"
    if "-pad-" in n or "texture" in n:
        return "texture"
    if "chord" in n:
        return "chords"
    return "drum"


def _strip_samples(inst):
    """Remove sample references (names, files, slice positions) from a pad, in place."""
    for l in inst.get("layersv", []):
        l["sampleName"] = ""
        l["sampleFile"] = ""
        l["sliceIndex"] = 128
        si = l.get("sliceInfo")
        if isinstance(si, dict):
            si["Start"] = 0
            si["End"] = 0
            si["LoopStart"] = 0
    inst.pop("partialPresetName", None)
    return inst


def _signature(inst, slots):
    clean = _strip_samples(copy.deepcopy(inst))
    clean.pop("randomPlaySeed", None)
    for l in clean.get("layersv", []):
        l.pop("sliceIncrementRngSeed", None)
    text = json.dumps([clean, slots], sort_keys=True)
    return hashlib.sha1(text.encode()).hexdigest()[:12]


def recipe_from_pad(inst, source, kit_type):
    """Turn a used pad into a recipe: (role, voices, slots, stripped instrument)."""
    layers = inst["layersv"]
    voices, slots = {}, []
    for idx, l in enumerate(layers):
        if not l.get("sampleName"):
            continue
        key = (l["sampleName"], l["sliceIndex"] if l["sliceIndex"] < 128 else -1)
        if key not in voices:
            voices[key] = len(voices)
        slots.append([idx, voices[key]])
    first = _layers_with_samples(inst)[0]
    role = recipe_role(first["sampleName"])
    whole = all(l["sliceIndex"] >= 128 for l in _layers_with_samples(inst))
    if role == "loop":
        role = "loop" if whole else "loopslice"
    shared_slices = (not whole) and len({l["sampleName"] for l in _layers_with_samples(inst)}) == 1
    return {
        "role": role, "kit_type": kit_type, "source": source, "voices": len(voices),
        "slots": slots, "sliced": not whole, "one_file": shared_slices,
        "coarse_tunes": sorted({l.get("coarseTune", 0) for l in _layers_with_samples(inst)}),
        "instrument": _strip_samples(copy.deepcopy(inst)),
    }


def recipe_from_empty_template(inst, name):
    voices = EMPTY_TEMPLATES[name]
    slots = [[i, i] for i in range(min(voices, len(inst["layersv"])))]
    return {"role": "generic", "kit_type": "template", "source": name, "voices": voices,
            "slots": slots, "sliced": False, "one_file": False, "coarse_tunes": [0],
            "instrument": _strip_samples(copy.deepcopy(inst))}


def _skeleton(header, obj, kit_type, name):
    """A whole track with its pads emptied: the program FX chain, Q-links, mixer and so on."""
    obj = copy.deepcopy(obj)
    data = obj["data"]
    instruments = data["program"]["drum"]["instruments"]
    empty = next((i for i in reversed(instruments) if not _layers_with_samples(i)), None)
    if empty is None:
        empty = _strip_samples(copy.deepcopy(instruments[-1]))
    sample_entry = copy.deepcopy(data["samples"][0]) if data.get("samples") else {
        "version": 1, "name": "", "path": "", "loadImpl": 0,
        "metadata": {"tempo": 0.0, "rootNote": 60, "tune": 0.0, "key": "C Chromatic"}}
    n = len(instruments)
    data["program"]["drum"]["instruments"] = []
    data["samples"] = []
    fx = [e["plugin"]["description"].get("name", "?")
          for e in data["program"].get("mixable", {}).get("inserts", {}).get("effects", [])]
    return {"kit_type": kit_type, "source": name, "header": header.decode("utf-8"),
            "track": obj, "empty_instrument": empty, "instrument_count": n,
            "sample_entry": sample_entry, "fx": fx}


def learn(sources, log=print):
    """Scan folders/files for MPCe .xtd tracks and build a library dict."""
    files = []
    for src in sources:
        src = Path(src).expanduser()
        if src.is_file() and src.suffix.lower() == ".xtd":
            files.append(src)
        elif src.is_dir():
            files.extend(p for p in src.rglob("*.xtd")
                         if not any(part.startswith(".") for part in p.parts))
    files = sorted(set(files))
    recipes, skeletons, seen, done_names = {}, [], {}, set()
    colour_votes = {}
    for f in files:
        try:
            header, obj = load_xtd(f)
        except Exception as e:  # noqa: BLE001 - report and keep going
            log(f"  skip {f.name}: {e}")
            continue
        prog = obj["data"]["program"]
        if prog.get("type") != 0:
            continue
        name = f.stem
        instruments = prog["drum"]["instruments"]
        used = [(i, inst) for i, inst in enumerate(instruments) if _layers_with_samples(inst)]
        empty_name = name.lower()
        is_empty_template = empty_name in EMPTY_TEMPLATES
        if not used and not is_empty_template:
            continue
        kit_type = kit_type_of(name)
        if is_empty_template:
            r = recipe_from_empty_template(instruments[0], empty_name)
            r["id"] = _signature(r["instrument"], r["slots"])
            recipes.setdefault(r["id"], dict(r, weight=0))["weight"] += 1
            log(f"  {name}: template recipe ({r['voices']} voices)")
            continue
        # An MPCe kit has pads driven by pad position (X 29, Y 30, distance from centre 31)
        # or X/Y articulations. Ordinary kits are skipped.
        mpce = any(any(m.get("link.source") in POSITION_SOURCES for m in inst.get("modLinks", []))
                   or inst.get("articulationUseXY") for _, inst in used)
        if not mpce:
            log(f"  skip {name}: not an MPCe kit (no pad-position modulation)")
            continue
        if name in done_names:
            continue
        done_names.add(name)
        count = 0
        pad_colours = prog.get("programPads", {}).get("pads", {})
        for i, inst in used:
            c = pad_colours.get(f"value{i}")
            if isinstance(c, int) and c not in (0, 0x202020):
                role = recipe_role(_layers_with_samples(inst)[0]["sampleName"])
                votes = colour_votes.setdefault(role, {})
                votes[c] = votes.get(c, 0) + 1
            r = recipe_from_pad(inst, f"{name} pad {i + 1}", kit_type)
            # The position in a kit matters for tuned instrument kits (sub/texture ladders).
            r["pad"] = i
            r["id"] = _signature(r["instrument"], r["slots"]) + (f"-{i}" if kit_type in ("sub", "texture") else "")
            if r["id"] in recipes:
                recipes[r["id"]]["weight"] += 1
            else:
                recipes[r["id"]] = dict(r, weight=1)
                count += 1
        skeletons.append(_skeleton(header, obj, kit_type, name))
        seen[kit_type] = seen.get(kit_type, 0) + 1
        log(f"  {name}: {len(used)} pads, {count} new recipes ({kit_type})")
    if not recipes:
        raise LibraryError("no MPCe pads found - point learn at MPCe expansions you own")
    colours = dict(DEFAULT_COLOURS)
    for role, votes in colour_votes.items():
        if sum(votes.values()) >= 2:
            colours[role] = max(votes, key=votes.get)
    return {"version": 2, "recipes": list(recipes.values()), "skeletons": skeletons,
            "colours": colours, "sources": [str(s) for s in sources]}


def save(lib, path=DEFAULT_LIBRARY):
    path = Path(path).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(gzip.compress(json.dumps(lib).encode("utf-8"), compresslevel=6, mtime=0))
    return path


def load(path=DEFAULT_LIBRARY):
    path = Path(path).expanduser()
    if not path.is_file():
        raise LibraryError(f"no recipe library at {path} - run: mpce-kitmaker learn")
    return Library(json.loads(gzip.decompress(path.read_bytes())), path)


class Library:
    def __init__(self, data, path=None):
        self.path = path
        self.recipes = data["recipes"]
        self.skeletons = data["skeletons"]
        self.colours = dict(DEFAULT_COLOURS, **data.get("colours", {}))
        self.by_role = {}
        for r in self.recipes:
            self.by_role.setdefault(r["role"], []).append(r)

    def colour(self, role):
        return self.colours.get(role, DEFAULT_COLOURS.get(role, 0x00AAFF))

    def stats(self):
        return {role: (len(rs), sum(r["weight"] for r in rs)) for role, rs in sorted(self.by_role.items())}

    def pick(self, rng, role, fallbacks=(), max_voices=None, kit_types=None, generic_chance=0.15):
        """Random recipe for a role (weighted by how often the pad design was used)."""
        def ok(r):
            return ((max_voices is None or r["voices"] <= max_voices)
                    and (kit_types is None or r["kit_type"] in kit_types))

        def choose(pool):
            xy = [r for r in pool if responds_to_position(r)]  # MPCe pads first
            return _weighted(rng, xy or pool)

        if self.by_role.get("generic") and rng.random() < generic_chance and role not in (
                "loop", "loopslice", "bass", "texture"):
            pool = [r for r in self.by_role["generic"] if ok(r)]
            if pool:
                return choose(pool)
        for rl in (role,) + tuple(fallbacks):
            pool = [r for r in self.by_role.get(rl, []) if ok(r)]
            if pool:
                return choose(pool)
        for rl in (role,) + tuple(fallbacks) + ("generic",):  # relax the voice limit
            pool = self.by_role.get(rl, [])
            if pool:
                return choose(pool)
        return None

    def instrument_sets(self, kit_type):
        """Recipes of each tuned instrument kit (sub/texture), in pad order, grouped by source."""
        sets = {}
        for r in self.recipes:
            if r["kit_type"] == kit_type:
                sets.setdefault(r["source"].rsplit(" pad ", 1)[0], []).append(r)
        return [sorted(v, key=lambda r: r["pad"]) for v in sets.values() if len(v) >= 8]

    def skeleton(self, rng, kit_type):
        pool = [s for s in self.skeletons if s["kit_type"] == kit_type and s["fx"]] or \
               [s for s in self.skeletons if s["kit_type"] == kit_type] or \
               [s for s in self.skeletons if s["kit_type"] == "drum"] or self.skeletons
        if not pool:
            raise LibraryError("the library has no kit skeletons - relearn from MPCe kits")
        return rng.choice(pool)


def responds_to_position(recipe):
    inst = recipe["instrument"]
    return (any(m.get("link.source") in POSITION_SOURCES for m in inst.get("modLinks", []))
            or bool(inst.get("articulationUseXY")))


def _weighted(rng, pool):
    total = sum(r.get("weight", 1) for r in pool)
    x = rng.uniform(0, total)
    for r in pool:
        x -= r.get("weight", 1)
        if x <= 0:
            return r
    return pool[-1]


def new_rng(seed):
    return random.Random(seed)
