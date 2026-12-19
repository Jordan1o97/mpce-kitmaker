"""Turn a scanned sample pack into an MPC expansion folder full of MPCe kits."""

import math
import re
import shutil
import subprocess
import tempfile
from array import array
from dataclasses import dataclass, field
from pathlib import Path
from xml.sax.saxutils import escape

from . import audio
from .cover import convert_image, draw_cover, find_pack_image
from .scan import CATEGORIES
from .template import Template, save_xtd
from .vendor import make_xpn

# 16 pads, bank A. Pad 0 is A01 (bottom-left). (category, fallback categories)
PAD_LAYOUT = [
    ("kick", []),            ("kick", []),            ("snare", []),          ("clap", ["snare"]),
    ("hat_closed", []),      ("hat_closed", []),      ("hat_open", ["cymbal", "hat_closed"]),
    ("rim", ["perc"]),
    ("perc", []),            ("perc", []),            ("shaker", ["perc"]),   ("tom", ["perc"]),
    ("cymbal", ["hat_open"]), ("808", ["kick"]),      ("fx", ["vox", "perc"]),
    ("vox", ["fx", "perc"]),
]
HAT_MUTE_GROUP = 1
LETTERS = "ABCDEFGHIJKLMNOP"


class BuildError(Exception):
    pass


@dataclass
class Options:
    title: str
    manufacturer: str = "MPCe Kitmaker"
    identifier: str = ""
    version: str = "1.0.0"
    description: str = ""
    hits_per_pad: int = 8
    max_kits: int = 24
    fx: bool = False
    oneshots: bool = True
    previews: bool = True
    trim: bool = True
    cover: str = ""
    preview_bpm: float = 92.0


@dataclass
class BuildReport:
    folder: Path = None
    kits: list = field(default_factory=list)  # (kit name, {pad: (label, n hits)})
    reused: set = field(default_factory=set)
    unused: dict = field(default_factory=dict)
    oneshots: int = 0
    cover_source: str = ""
    errors: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    notes: list = field(default_factory=list)


def clean_name(text, limit=40):
    text = text.replace("-", " ").replace("_", " ")
    text = re.sub(r"[^A-Za-z0-9 &'.()!]", "", text)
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


def plan_kits(scan_result, hits_per_pad, max_kits):
    """Decide how many kits to make and which hits go on which pad.

    Returns (kits, reused_categories, unused_counts) where kits is a list of
    {pad_index: (category, [Hit, ...])}.
    """
    pools = {c: list(v) for c, v in scan_result.hits.items()}
    # Which category feeds each pad (its own, else the first fallback that has hits).
    sources = {}
    for pad, (cat, fallbacks) in enumerate(PAD_LAYOUT):
        src = next((c for c in [cat] + fallbacks if pools.get(c)), None)
        if src:
            sources[pad] = (cat, src)
    if not sources:
        raise BuildError("no usable drum one-shots found in the pack")
    # Only a category's own pads consume its hits; fallback pads borrow from them below.
    pads_per_source = {}
    for cat, src in sources.values():
        if cat == src:
            pads_per_source[src] = pads_per_source.get(src, 0) + 1
    for cat, src in sources.values():
        pads_per_source.setdefault(src, 1)  # a source used only as a fallback

    # Enough kits that the biggest category fits at hits_per_pad per pad.
    demand = max(len(pools[s]) / float(hits_per_pad * n) for s, n in pads_per_source.items())
    n_kits = max(1, min(max_kits, math.ceil(demand)))

    # Split each source's hits evenly over every pad slot that draws on it, in order, so
    # neighbouring (similar) files share a pad and nothing repeats unless the pool is short.
    slot_hits, reused, unused = {}, set(), {}
    for src, n_pads in pads_per_source.items():
        pool = pools[src]
        slots = n_kits * n_pads
        if len(pool) >= slots:
            base, extra = divmod(len(pool), slots)
            chunks, pos = [], 0
            for s in range(slots):
                size = base + (1 if s < extra else 0)
                chunks.append(pool[pos:pos + min(size, hits_per_pad)])
                pos += size
            left = len(pool) - sum(len(c) for c in chunks)
            if left:
                unused[src] = left
        else:
            reused.add(src)
            per = max(1, min(hits_per_pad, len(pool)))
            chunks = [[pool[(s * per + i) % len(pool)] for i in range(per)] for s in range(slots)]
        slot_hits[src] = chunks

    own = {s for c, s in sources.values() if c == s}
    # own pads come first so fallback pads know which chunks this kit already plays
    kits, taken = [], {s: 0 for s in slot_hits}
    for _ in range(n_kits):
        kit, borrowed = {}, {}
        for pad in sorted(sources, key=lambda p: (sources[p][0] != sources[p][1], p)):
            cat, src = sources[pad]
            chunks = slot_hits[src]
            if cat == src or src not in own:
                kit[pad] = (cat, src, chunks[taken[src] % len(chunks)])
                taken[src] += 1
            else:
                # borrow a chunk the category's own pads in this kit aren't playing
                b = borrowed.get(src, 0)
                borrowed[src] = b + 1
                kit[pad] = (cat, src, chunks[(taken[src] + b) % len(chunks)])
        kits.append(kit)
    return kits, reused, unused


class _Decoder:
    def __init__(self, trim):
        self.trim = trim
        self.cache = {}

    def get(self, hit):
        key = str(hit.path)
        if key not in self.cache:
            pcm = audio.decode(hit.path)
            if self.trim:
                pcm = audio.trim_silence(pcm)
            if audio.frames_of(pcm) < 32:
                raise audio.AudioError(f"{hit.rel} is empty after decoding")
            self.cache[key] = pcm
        return self.cache[key]


def write_manifest(folder, opts, identifier, image_name):
    desc = opts.description or f"MPCe drum kits built from {opts.title}."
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


# ------------------------------------------------------------------------------- previews

def _pattern(pads, steps_per_bar=16, bars=2):
    """(step, pad, gain) events for a short groove using whatever pads the kit has."""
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
    if len({p for _, p, _ in ev}) < 2:  # no groove possible: audition each pad in turn
        ev = [(i * 2, p, 0.9) for i, p in enumerate(sorted(pads))]
    return ev


def render_preview(dest_mp3, pad_hits, bpm):
    """Mix a 2-bar groove from the first hit of each pad and encode it as MP3."""
    step = 60.0 / bpm / 4
    events = _pattern(set(pad_hits))
    if not events:
        return False
    max_len = int(audio.RATE * 1.5)
    last = max(s for s, _, _ in events)
    total = int((last * step + 1.6) * audio.RATE)
    mix = array("i", bytes(4 * total * 2))
    samples = {p: audio.s24_to_s16(pcm)[:max_len * 2] for p, pcm in pad_hits.items()}
    for s, pad, gain in events:
        src = samples[pad]
        start = int(s * step * audio.RATE) * 2
        g = int(gain * 0.6 * 1024)
        end = min(len(mix), start + len(src))
        for i in range(start, end):
            mix[i] += (src[i - start] * g) >> 10
    out = array("h", (max(-32768, min(32767, v)) for v in mix))
    with tempfile.TemporaryDirectory() as td:
        wav = Path(td) / "p.wav"
        import wave
        with wave.open(str(wav), "wb") as w:
            w.setnchannels(2)
            w.setsampwidth(2)
            w.setframerate(audio.RATE)
            w.writeframes(out.tobytes())
        proc = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", str(wav),
                               "-codec:a", "libmp3lame", "-b:a", "160k", str(dest_mp3)],
                              capture_output=True)
    return proc.returncode == 0


# ---------------------------------------------------------------------------------- build

def build(pack_dir, scan_result, template: Template, out_dir, opts: Options, force=False, log=print):
    pack_dir = Path(pack_dir)
    pack = clean_name(opts.title)
    identifier = opts.identifier or default_identifier(opts.manufacturer, opts.title)
    if not make_xpn.is_valid_identifier(identifier):
        raise BuildError(f"identifier {identifier!r} is invalid: it needs at least two dots, "
                         "and no leading/trailing or double dots")
    if not re.fullmatch(r"[A-Za-z0-9._-]+", identifier):
        raise BuildError("identifier may only use A-Z a-z 0-9 . - _")
    normalise_version(opts.version)

    out_dir = Path(out_dir).expanduser()
    final = out_dir / identifier
    if final.exists() and not force:
        raise BuildError(f"{final} already exists (use --force to replace it)")
    out_dir.mkdir(parents=True, exist_ok=True)
    # Build in a staging folder whose last part is already named after the identifier, then
    # move it into place, so a failed build never leaves a half-written expansion behind.
    staging = out_dir / (identifier + ".partial")
    if staging.exists():
        shutil.rmtree(staging)
    work = staging / identifier
    work.mkdir(parents=True)

    report = BuildReport()
    kits, report.reused, report.unused = plan_kits(scan_result, opts.hits_per_pad, opts.max_kits)
    decoder = _Decoder(opts.trim)
    kits_dir = work / "MPCe Kits"
    kits_dir.mkdir()

    try:
        for k, kit in enumerate(kits, 1):
            kit_name = f"Kit-MPCe-{pack} {k:02d}"
            data_dir = kits_dir / f"{kit_name}_[TrackData]"
            data_dir.mkdir()
            pads, summary, first_hits = {}, {}, {}
            label_count = {}
            for pad, (cat, source, hits) in sorted(kit.items()):
                label = CATEGORIES[source][0]  # name pads for what they hold
                label_count[label] = label_count.get(label, 0) + 1
                pcms = []
                for h in hits:
                    try:
                        pcms.append(decoder.get(h))
                    except audio.AudioError as e:
                        log(f"  skipping {h.rel}: {e}")
                if not pcms:
                    continue
                dup = sum(1 for p, (_, src, _) in kit.items() if src == source) > 1
                suffix = f" {LETTERS[label_count[label] - 1]}" if dup else ""
                sample_name = f"MPCe-{pack} {k:02d} {label}{suffix}"
                frames = audio.write_sliced_wav(data_dir / f"{sample_name}.wav", pcms)
                pads[pad] = {
                    "sample_name": sample_name, "sample_file": f"{sample_name}.wav",
                    "frames": frames, "num_slices": len(pcms),
                    "colour": CATEGORIES[source][2],
                    "mute_group": HAT_MUTE_GROUP if source in ("hat_closed", "hat_open") else 0,
                    "mono": source in ("hat_closed", "hat_open"),
                }
                first_hits[pad] = pcms[0]
                summary[pad] = (label + suffix, len(pcms), source)
            if not pads:
                shutil.rmtree(data_dir)
                continue
            track = template.build_kit(kit_name, pads, fx_enabled=opts.fx)
            save_xtd(kits_dir / f"{kit_name}.xtd", template.header, track)
            if opts.previews:
                prev = kits_dir / "[Previews]"
                prev.mkdir(exist_ok=True)
                render_preview(prev / f"{kit_name}.xtd.mp3", first_hits, opts.preview_bpm)
            report.kits.append((kit_name, summary))
            log(f"  {kit_name}: {len(pads)} pads")

        if opts.oneshots:
            shots = work / "One Shots"
            names = set()
            for cat, hits in scan_result.hits.items():
                if not hits:
                    continue
                label, tag, _ = CATEGORIES[cat]
                d = shots / label
                d.mkdir(parents=True, exist_ok=True)
                for h in hits:
                    base = f"{tag}-{pack}-{clean_name(h.path.stem, 60)}"
                    name, i = base, 2
                    while name.lower() in names:
                        name, i = f"{base} {i}", i + 1
                    names.add(name.lower())
                    try:
                        audio.write_plain_wav(d / f"{name}.wav", audio.decode(h.path))
                        report.oneshots += 1
                    except audio.AudioError as e:
                        log(f"  skipping one-shot {h.rel}: {e}")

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


def package_xpn(folder, dest=None):
    folder = Path(folder)
    dest = Path(dest) if dest else folder.parent / (folder.name + ".xpn")
    rc = make_xpn.main([str(folder), str(dest)])
    if rc != 0:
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
