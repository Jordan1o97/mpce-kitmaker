"""Find the one-shots in a sample pack and sort them into drum categories by name."""

import re
from dataclasses import dataclass, field
from pathlib import Path

from .audio import duration_seconds

AUDIO_EXTS = {".wav", ".aif", ".aiff", ".flac", ".mp3", ".ogg", ".m4a"}

# category -> (display label, MPC tag used in file names, pad colour 0xRRGGBB)
CATEGORIES = {
    "kick":       ("Kick",       "Kick",       0xFF2A00),
    "snare":      ("Snare",      "Snare",      0xFFB000),
    "clap":       ("Clap",       "Clap",       0xFFE000),
    "hat_closed": ("Closed Hat", "Hat-Closed", 0x00D0FF),
    "hat_open":   ("Open Hat",   "Hat-Open",   0x0080FF),
    "rim":        ("Rim",        "Rim",        0xFF7A00),
    "perc":       ("Perc",       "Percussion", 0x30FF60),
    "shaker":     ("Shaker",     "Shaker",     0x90FF20),
    "tom":        ("Tom",        "Tom",        0xC040FF),
    "cymbal":     ("Cymbal",     "Cymbal",     0x40FFE0),
    "808":        ("808",        "808",        0xFF0060),
    "fx":         ("FX",         "FX",         0xA0A0FF),
    "vox":        ("Vox",        "Vocal",      0xFF60C0),
}

# Checked in this order; the first category whose keywords match wins.
KEYWORDS = [
    ("hat_open",   {"openhat", "openhats", "ohh", "oh", "ohat", "opnhat"}),
    ("kick",       {"kick", "kik", "kck", "bd", "bassdrum", "kicks"}),
    ("clap",       {"clap", "clp", "handclap", "claps"}),
    ("rim",        {"rim", "rimshot", "rims", "xstick", "sidestick", "stick", "snap", "snaps",
                    "snp", "fingersnap", "click"}),
    ("snare",      {"snare", "snr", "sd", "snares"}),
    ("hat_closed", {"hat", "hats", "hh", "hihat", "hihats", "chh", "ch", "closedhat", "chat",
                    "hhc"}),
    ("tom",        {"tom", "toms", "floortom"}),
    ("cymbal",     {"crash", "ride", "cymbal", "cym", "splash", "china", "cymbals", "crashes",
                    "rides"}),
    ("shaker",     {"shaker", "shk", "shakers", "tamb", "tambourine", "tamborine", "maraca",
                    "maracas", "cabasa"}),
    ("808",        {"808", "808s", "sub", "subs", "bass"}),
    ("vox",        {"vox", "vocal", "vocals", "voice", "chant", "chants", "adlib", "adlibs",
                    "shout", "shouts", "spoken"}),
    ("fx",         {"fx", "sfx", "riser", "risers", "impact", "impacts", "sweep", "sweeps",
                    "noise", "whoosh", "reverse", "uplifter", "downlifter", "transition",
                    "texture", "scratch", "scratches", "vinyl", "laser", "zap"}),
    ("perc",       {"perc", "percs", "percussion", "conga", "congas", "bongo", "bongos",
                    "cowbell", "block", "woodblock", "clave", "claves", "tabla", "timbale",
                    "timbales", "triangle", "guiro", "agogo", "bell", "bells", "foley", "hit",
                    "hits", "djembe", "cajon", "knock", "metal", "tick"}),
]
# "open hat" written as two words, and "open" alongside a hat word.
OPEN_WORDS = {"open", "opn", "opened"}
HAT_WORDS = {"hat", "hats", "hh", "hihat", "hihats"}

LOOP_WORDS = {"loop", "loops", "bpm", "break", "breaks", "groove", "grooves", "fill", "fills",
              "stem", "stems", "construction", "kit-loop", "midi"}
LOOP_FOLDER_WORDS = {"loop", "loops", "stem", "stems", "construction", "midi", "breaks"}
MELODIC_WORDS = {"synth", "keys", "piano", "pad", "pads", "lead", "leads", "pluck", "plucks",
                 "chord", "chords", "guitar", "melody", "melodic", "arp", "strings", "brass",
                 "organ", "rhodes", "bell-melody", "keygroup", "multisample"}
BPM_RE = re.compile(r"\b\d{2,3}\s?bpm\b|\bbpm\s?\d{2,3}\b", re.I)


def tokens(text):
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)  # camelCase -> words
    text = text.lower().replace("hi-hat", "hihat").replace("hi hat", "hihat") \
        .replace("open hat", "openhat").replace("closed hat", "closedhat") \
        .replace("bass drum", "bassdrum").replace("side stick", "sidestick")
    found = []
    for t in re.findall(r"[a-z0-9]+", text):
        found.append(t)
        stripped = t.rstrip("0123456789")
        if stripped and stripped != t:
            found.append(stripped)
        lead = t.lstrip("0123456789")
        if lead and lead != t:
            found.append(lead)
    return found


def classify_words(words):
    ws = set(words)
    if ws & OPEN_WORDS and ws & HAT_WORDS:
        return "hat_open"
    for cat, keys in KEYWORDS:
        if ws & keys:
            return cat
    # substring fallback for longer keywords glued to other text ("hardkick", "trapsnare")
    for cat, keys in KEYWORDS:
        for k in keys:
            if len(k) >= 4 and any(k in w for w in ws):
                return cat
    return None


@dataclass
class Hit:
    path: Path
    rel: str
    category: str
    seconds: float


@dataclass
class ScanResult:
    hits: dict = field(default_factory=lambda: {c: [] for c in CATEGORIES})
    skipped: list = field(default_factory=list)  # (rel path, reason)

    def count(self):
        return sum(len(v) for v in self.hits.values())


def natural_key(s):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


def is_junk(p):
    return any(part.startswith(".") or part == "__MACOSX" for part in p.parts)


def scan(pack_dir, max_seconds=6.0, include_unknown=True):
    """Walk a sample pack and return its drum one-shots, grouped by category."""
    pack_dir = Path(pack_dir)
    result = ScanResult()
    files = [p for p in pack_dir.rglob("*")
             if p.is_file() and p.suffix.lower() in AUDIO_EXTS and not is_junk(p.relative_to(pack_dir))]
    files.sort(key=lambda p: natural_key(str(p.relative_to(pack_dir))))
    seen = set()
    for p in files:
        rel = str(p.relative_to(pack_dir))
        stem_key = (str(p.parent), p.stem.lower())
        if stem_key in seen:
            result.skipped.append((rel, "duplicate (same name, other format)"))
            continue
        seen.add(stem_key)

        name_words = tokens(p.stem)
        folder_words = []
        for part in reversed(p.relative_to(pack_dir).parts[:-1]):
            folder_words.append(tokens(part))
        all_words = set(name_words).union(*folder_words) if folder_words else set(name_words)

        folder_flat = set().union(*folder_words) if folder_words else set()
        if (set(name_words) & LOOP_WORDS or folder_flat & LOOP_FOLDER_WORDS
                or BPM_RE.search(rel)):
            result.skipped.append((rel, "loop"))
            continue
        cat = classify_words(name_words)
        if cat is None:
            for fw in folder_words:  # nearest folder first
                cat = classify_words(fw)
                if cat:
                    break
        if cat is None and all_words & MELODIC_WORDS:
            result.skipped.append((rel, "melodic / not a drum"))
            continue
        if cat is None:
            if not include_unknown:
                result.skipped.append((rel, "unrecognised name"))
                continue
            cat = "perc"

        secs = duration_seconds(p)
        if secs is None:
            result.skipped.append((rel, "unreadable audio"))
            continue
        if secs > max_seconds:
            result.skipped.append((rel, f"too long for a one-shot ({secs:.1f}s)"))
            continue
        result.hits[cat].append(Hit(p, rel, cat, secs))
    return result
