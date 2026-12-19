"""Read an MPC 3 MPCe drum track (.xtd) and write new kits that copy its MPCe pad setup.

An MPC 3 track file is gzip( header lines + JSON ). The header is five text lines
("ACVS", software version, data type, "json", platform) and the JSON's "data" object is the
track, whose "program" holds 128 pad "instruments", each with its sample "layersv".

An MPCe pad in the template has 8 layers that point at different slices of one sample and a
non-zero "layerCrossfade", so where the pad is touched picks/blends the layers. This module
clones such a pad for every new pad and re-points its layers at the new sample's slices.
"""

import copy
import gzip
import json
import os
from pathlib import Path


class TemplateError(Exception):
    pass


DEFAULT_TEMPLATE_DIRS = [Path.home() / "Music" / "MPC" / "templates"]


def find_template(explicit=None):
    if explicit:
        p = Path(explicit).expanduser()
        if not p.is_file():
            raise TemplateError(f"template not found: {p}")
        return p
    env = os.environ.get("MPCE_TEMPLATE")
    if env and Path(env).expanduser().is_file():
        return Path(env).expanduser()
    for d in DEFAULT_TEMPLATE_DIRS:
        found = sorted(d.glob("*.xtd")) if d.is_dir() else []
        if found:
            return found[0]
    raise TemplateError(
        "no MPCe template found. Save an MPCe drum track from your MPC (or use one from an "
        "MPCe expansion you own) and put the .xtd in ~/Music/MPC/templates/, or pass --template.")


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
    body = json.dumps(obj, indent=4, ensure_ascii=False).encode("utf-8")
    Path(path).write_bytes(gzip.compress(header + body, compresslevel=9, mtime=0))


def _has_sample(inst):
    return any(l.get("sampleName") for l in inst.get("layersv", []))


def _is_mpce_pad(inst):
    layers = inst.get("layersv", [])
    return (inst.get("layerCrossfade", 0) != 0 and len(layers) >= 4
            and all(l.get("sampleName") and l.get("sliceIndex", 128) < 128 for l in layers))


class Template:
    def __init__(self, path, archetype_pad=None):
        self.path = Path(path)
        self.header, self.obj = load_xtd(path)
        data = self.obj.get("data", {})
        prog = data.get("program", {})
        if prog.get("type") != 0 or "drum" not in prog:
            raise TemplateError(f"{path}: the track's program is not a drum program")
        self.instruments = prog["drum"]["instruments"]
        self.track_name = data.get("name", "")

        if archetype_pad is not None:
            if not (0 <= archetype_pad < len(self.instruments)):
                raise TemplateError(f"--archetype-pad must be 0-{len(self.instruments) - 1}")
            self.archetype_index = archetype_pad
        else:
            self.archetype_index = self._pick_archetype()
        self.archetype = self.instruments[self.archetype_index]
        if not _has_sample(self.archetype):
            raise TemplateError(f"template pad {self.archetype_index} has no layers to copy")

        empties = [i for i, inst in enumerate(self.instruments) if not _has_sample(inst)]
        if not empties:
            raise TemplateError("template has no empty pad to use for unused pads")
        self.empty = self.instruments[empties[-1]]
        if not data.get("samples"):
            raise TemplateError("template track has no sample list")
        self.sample_entry = data["samples"][0]

    def _pick_archetype(self):
        """Prefer a neutral MPCe pad: crossfade on, all layers full velocity, polyphonic."""
        candidates = [(i, inst) for i, inst in enumerate(self.instruments) if _is_mpce_pad(inst)]
        if not candidates:
            raise TemplateError(
                "the template has no MPCe pad (a pad whose layers crossfade by position). "
                "Use a track saved from an MPCe kit.")

        def score(item):
            i, inst = item
            full_vel = all(l["velocityStart"] == 0 and l["velocityEnd"] == 127
                           for l in inst["layersv"])
            return (not full_vel, inst.get("monophonic", False), inst.get("layerCrossfade") != 1,
                    inst.get("whichMuteGroup", 0) != 0, -len(inst["layersv"]), i)

        return min(candidates, key=score)[0]

    def describe(self):
        rows = []
        for i, inst in enumerate(self.instruments):
            if not _has_sample(inst):
                continue
            names = sorted({l["sampleName"] for l in inst["layersv"] if l.get("sampleName")})
            rows.append((i, names, inst.get("layerCrossfade"), inst.get("zonePlayTime"),
                         len(inst["layersv"]), inst.get("whichMuteGroup"),
                         inst.get("monophonic")))
        return rows

    # ------------------------------------------------------------------ kit building

    def build_kit(self, kit_name, pads, fx_enabled=False):
        """Return a new track object.

        pads: dict pad_index -> dict(sample_name, sample_file, frames, num_slices,
              colour, mute_group, mono)
        """
        obj = copy.deepcopy(self.obj)
        data = obj["data"]
        prog = data["program"]
        # Q-link targets and clip names carry the track's (sometimes stale) name.
        old_names = {self.track_name, prog.get("name", "")} | set(_values_for_key(obj, "track"))
        _rename_track_refs(obj, old_names, kit_name)
        data["name"] = kit_name
        prog["name"] = kit_name

        # samples list (one entry per pad WAV)
        samples = []
        for p in sorted(pads):
            e = copy.deepcopy(self.sample_entry)
            e["name"] = pads[p]["sample_name"]
            e["path"] = pads[p]["sample_file"]
            md = e.setdefault("metadata", {})
            md["tempo"] = 0.0
            md["rootNote"] = 60
            md["tune"] = 0.0
            md["key"] = "C Chromatic"
            samples.append(e)
        data["samples"] = samples

        instruments = prog["drum"]["instruments"]
        for i in range(len(instruments)):
            instruments[i] = copy.deepcopy(self.empty)
        colours = prog.get("programPads", {}).get("pads", {})
        for i in range(len(instruments)):
            if f"value{i}" in colours:
                colours[f"value{i}"] = 0x202020

        for p, spec in pads.items():
            inst = copy.deepcopy(self.archetype)
            inst["whichMuteGroup"] = spec.get("mute_group", 0)
            inst["monophonic"] = bool(spec.get("mono", False))
            self._fill_layers(inst, spec)
            instruments[p] = inst
            if f"value{p}" in colours:
                colours[f"value{p}"] = spec["colour"]

        for effect in prog.get("mixable", {}).get("inserts", {}).get("effects", []):
            effect["enable"] = bool(fx_enabled)
        return obj

    def _fill_layers(self, inst, spec):
        layers = inst["layersv"]
        n_layers = len(layers)
        n = spec["num_slices"]
        frames = spec["frames"]
        per = max(1, n // n_layers)  # hits per position: >1 means round robin
        for j, layer in enumerate(layers):
            if n >= n_layers:
                base, cycle = j * per, per
            else:
                base, cycle = j % n, 1
            layer["active"] = True
            layer["mute"] = False
            layer["velocityStart"] = 0
            layer["velocityEnd"] = 127
            vol = layer.get("volume")
            if isinstance(vol, dict):
                vol["gainCoefficient"] = 1.0
                vol["controlValue"] = 1.0
            layer["sampleName"] = spec["sample_name"]
            layer["sampleFile"] = spec["sample_file"]
            layer["sliceIndex"] = base
            layer["sliceIncrement"] = 1 if cycle > 1 else 0
            layer["sliceCycleLength"] = cycle
            layer["sampleStart"] = 0
            layer["sampleEnd"] = 0
            si = layer.get("sliceInfo")
            if isinstance(si, dict):
                si["Start"] = 0
                si["End"] = max(0, frames - 1)
                si["LoopStart"] = 0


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
