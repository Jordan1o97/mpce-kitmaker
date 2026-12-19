"""MPC 3 track files (.xtd) and filling MPCe pad recipes with samples.

An MPC 3 track file is gzip( header lines + JSON ). The header is five text lines ("ACVS",
software version, data type, "json", platform); the JSON's "data" object is the track and its
"program" holds 128 pad "instruments", each with sample layers ("layersv").
"""

import copy
import gzip
import json
from dataclasses import dataclass
from pathlib import Path


class TemplateError(Exception):
    pass


def load_xtd(path):
    raw = gzip.decompress(Path(path).read_bytes())
    brace = raw.find(b"{")
    if brace < 0 or not raw.startswith(b"ACVS"):
        raise TemplateError(f"{path} is not an MPC 3 track file (missing ACVS header)")
    header = raw[:brace]
    lines = header.decode("utf-8").splitlines()
    if len(lines) < 4 or lines[2] != "SerialisableTrackData":
        raise TemplateError(f"{path} is a '{lines[2] if len(lines) > 2 else '?'}' file, "
                            "not a drum track (.xtd)")
    return header, json.loads(raw[brace:].decode("utf-8"))


def save_xtd(path, header, obj):
    if isinstance(header, str):
        header = header.encode("utf-8")
    body = json.dumps(obj, indent=4, ensure_ascii=False).encode("utf-8")
    Path(path).write_bytes(gzip.compress(header + body, compresslevel=9, mtime=0))


@dataclass
class SampleRef:
    """Where a recipe voice gets its sound: a WAV in the kit's _[TrackData] folder."""
    name: str          # sample (pool) name = file name without .wav
    frames: int        # length of the whole file
    slice_index: int   # 129 = the whole file, otherwise a slice stored in the file
    num_slices: int = 0


def fill_recipe(recipe, refs, extra_tune=0, tempo=None, warp=None, mute_group=None, mono=None):
    """A ready pad: the recipe's instrument with each layer pointed at its voice's sample."""
    inst = copy.deepcopy(recipe["instrument"])
    layers = inst["layersv"]
    rr = round_robin(recipe)
    use_rr = rr > 1 and len(refs) >= recipe["voices"] * rr and all(r.slice_index < 128 for r in refs)
    for layer_idx, voice in recipe["slots"]:
        if layer_idx >= len(layers):
            continue
        ref = refs[voice * rr] if use_rr else refs[voice % len(refs)]
        l = layers[layer_idx]
        if use_rr:
            l["sliceIncrement"], l["sliceCycleLength"] = 1, rr
        else:
            l["sliceIncrement"], l["sliceCycleLength"] = 0, 1
        l["active"] = True
        l["sampleName"] = ref.name
        l["sampleFile"] = ref.name + ".wav"
        l["sliceIndex"] = ref.slice_index
        l["sampleStart"] = 0
        l["sampleEnd"] = 0
        si = l.get("sliceInfo")
        if isinstance(si, dict):
            si["Start"] = 0
            si["End"] = max(0, ref.frames - 1)
            si["LoopStart"] = 0
        if extra_tune:
            l["coarseTune"] = max(-36, min(36, l.get("coarseTune", 0) + extra_tune))
            l["pitch"] = l["coarseTune"] + l.get("fineTune", 0) / 100.0
    if tempo is not None:
        inst["tempo"] = float(tempo)
    if warp is not None:
        inst["warpEnable"] = bool(warp)
        if warp:
            inst["bpmLock"] = True
        if not warp and tempo is None:
            inst["bpmLock"] = False  # unknown tempo: play the loop as recorded
    if mute_group is not None:
        inst["whichMuteGroup"] = mute_group
    if mono is not None:
        inst["monophonic"] = bool(mono)
    return inst


def round_robin(recipe):
    """How many hits a recipe's layers cycle through on repeated hits (1 = no round robin)."""
    return max([l.get("sliceCycleLength", 1) or 1 for l in recipe["instrument"]["layersv"]] + [1])


def sounds_needed(recipe):
    return recipe["voices"] * round_robin(recipe)


def build_track(skeleton, kit_name, pads, samples, colours=None, fx_enabled=True):
    """A complete track from a library skeleton.

    pads: {pad_index: filled instrument}; samples: [(name, tempo, key_text)];
    colours: {pad_index: 0xRRGGBB}.
    """
    obj = copy.deepcopy(skeleton["track"])
    data = obj["data"]
    prog = data["program"]
    old_names = {data.get("name", ""), prog.get("name", "")} | set(_values_for_key(obj, "track"))
    _rename_track_refs(obj, old_names, kit_name)
    data["name"] = kit_name
    prog["name"] = kit_name

    entries = []
    for name, tempo, key in samples:
        e = copy.deepcopy(skeleton["sample_entry"])
        e["name"] = name
        e["path"] = name + ".wav"
        md = e.setdefault("metadata", {})
        md["tempo"] = float(tempo or 0.0)
        md["rootNote"] = 60
        md["tune"] = 0.0
        md["key"] = key or "C Chromatic"
        entries.append(e)
    data["samples"] = entries

    n = skeleton["instrument_count"]
    instruments = [copy.deepcopy(skeleton["empty_instrument"]) for _ in range(n)]
    for p, inst in pads.items():
        instruments[p] = inst
    prog["drum"]["instruments"] = instruments

    prog_pads = prog.get("programPads", {})
    if isinstance(prog_pads.get("PadsFollowTrackColour"), dict):
        prog_pads["PadsFollowTrackColour"]["value0"] = False  # show our per-pad colours
    pad_colours = prog_pads.get("pads", {})
    for i in range(n):
        if f"value{i}" in pad_colours:
            pad_colours[f"value{i}"] = (colours or {}).get(i, 0x202020)
    if not fx_enabled:
        for effect in prog.get("mixable", {}).get("inserts", {}).get("effects", []):
            effect["enable"] = False
    return obj


def _values_for_key(node, key):
    if isinstance(node, dict):
        for k, v in node.items():
            if k == key and isinstance(v, str):
                yield v
            else:
                yield from _values_for_key(v, key)
    elif isinstance(node, list):
        for v in node:
            yield from _values_for_key(v, key)


def _rename_track_refs(node, old_names, new_name):
    """Q-link targets and clip names refer to the track by name; point them at the new one."""
    old = {n for n in old_names if n}
    stripped = {n.strip() for n in old}
    if isinstance(node, dict):
        for k, v in node.items():
            if isinstance(v, str) and k in ("track", "name") and (v in old or v.strip() in stripped):
                node[k] = new_name
            else:
                _rename_track_refs(v, old_names, new_name)
    elif isinstance(node, list):
        for v in node:
            _rename_track_refs(v, old_names, new_name)
