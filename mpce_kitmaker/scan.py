"""Find the sounds in a sample pack and sort them by name: drum one-shots by category,
melodic one-shots by instrument family, and loops (with BPM and key when the name gives them)."""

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
    ("808",        {"808", "808s"}),
    ("vox",        {"vox", "vocal", "vocals", "voice", "chant", "chants", "adlib", "adlibs",
                    "shout", "shouts", "spoken"}),
    ("fx",         {"fx", "sfx", "riser", "risers", "impact", "impacts", "sweep", "sweeps",
                    "noise", "whoosh", "reverse", "uplifter", "downlifter", "transition",
                    "scratch", "scratches", "vinyl", "laser", "zap"}),
    ("perc",       {"perc", "percs", "percussion", "conga", "congas", "bongo", "bongos",
                    "cowbell", "block", "woodblock", "clave", "claves", "tabla", "timbale",
                    "timbales", "triangle", "guiro", "agogo", "foley", "hit",
                    "hits", "djembe", "cajon", "knock", "metal", "tick"}),
]
# "open hat" written as two words, and "open" alongside a hat word.
OPEN_WORDS = {"open", "opn", "opened"}
HAT_WORDS = {"hat", "hats", "hh", "hihat", "hihats"}

# Melodic one-shot families, checked in this order.
MELODIC_ROLES = {
    "vocal": {"vocal", "vocals", "vox", "voice", "adlib", "adlibs", "chop", "chops", "acapella",
              "acappella", "hook"},
    "texture": {"pad", "pads", "texture", "textures", "ambient", "drone", "drones", "atmos",
                "atmosphere", "atmospheres", "soundscape"},
    "bass": {"bass", "sub", "subs", "subbass", "reese", "bassline"},
    "keys": {"piano", "rhodes", "ep", "keys", "key", "pianet", "toy", "wurli", "wurlitzer",
             "organ", "clav", "clavinet", "chord", "chords", "stab", "stabs", "epiano"},
    "guitar": {"guitar", "guitars", "gtr", "guit"},
    "orchestral": {"brass", "strings", "string", "flute", "horns", "horn", "orch", "orchestral",
                   "violin", "cello", "sax", "trumpet", "woodwind", "choir"},
    "bell": {"bell", "bells", "mallet", "mallets", "marimba", "kalimba", "vibes", "glock",
             "celesta", "music box"},
    "synth": {"synth", "synths", "pluck", "plucks", "lead", "leads", "arp", "saw", "square",
              "poly", "brass synth"},
    "melodic": {"melodic", "melody", "melodies", "oneshot", "oneshots", "note", "notes"},
}
MELODIC_ORDER = ["vocal", "texture", "bass", "keys", "guitar", "orchestral", "bell", "synth", "melodic"]
MELODIC_LABELS = {"vocal": "Vocals", "texture": "Pads", "bass": "Bass", "keys": "Keys", "guitar": "Guitar",
                  "orchestral": "Orchestral", "bell": "Bells", "synth": "Synth",
                  "melodic": "Melodic"}

LOOP_WORDS = {"loop", "loops", "bpm", "break", "breaks", "groove", "grooves", "fill", "fills",
              "stem", "stems", "construction", "kit-loop"}
LOOP_FOLDER_WORDS = {"loop", "loops", "stem", "stems", "construction", "breaks", "grooves"}
SKIP_FOLDER_WORDS = {"midi", "presets", "preset", "project", "projects", "docs"}
BPM_RE = re.compile(r"(?<![0-9])(\d{2,3})\s?bpm|bpm\s?(\d{2,3})(?![0-9])", re.I)
BARE_NUM_RE = re.compile(r"(?:^|[ _\-])(\d{2,3})(?:$|[ _\-])")
KEY_RE = re.compile(r"(?:^|[ _\-(\[])([A-G])([#b]|sharp|flat)?[ _\-]?((?i:minor|major|min|maj)|m(?![a-z]))?(?:\d{1,2})?(?=$|[ _\-)\]])")
NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
FLATS = {"Db": "C#", "Eb": "D#", "Gb": "F#", "Ab": "G#", "Bb": "A#", "Cb": "B", "Fb": "E"}


def melodic_role(words):
    ws = set(words)
    for role in MELODIC_ORDER:
        if ws & MELODIC_ROLES[role]:
            return role
    return None


def detect_bpm(name):
    m = BPM_RE.search(name)
    if m:
        v = int(m.group(1) or m.group(2))
        return float(v) if 50 <= v <= 220 else None
    for m in BARE_NUM_RE.finditer(name):
        v = int(m.group(1))
        if 60 <= v <= 200:
            return float(v)
    return None


def detect_key(name):
    """('A#', 'Minor') style key from names like 'Pad Bbm', 'Keys_F#_min', 'Loop 90 Am'."""
    best = None
    for m in KEY_RE.finditer(" " + re.sub(r"[^\x00-\x7f]+", " ", name.replace("♯", "#").replace("♭", "b")).replace(".", " ") + " "):
        note, acc, qual = m.group(1), m.group(2) or "", (m.group(3) or "").lower()
        if acc in ("sharp",):
            acc = "#"
        elif acc in ("flat",):
            acc = "b"
        n = note + acc
        n = FLATS.get(n, n)
        if n not in NOTE_NAMES:
            continue
        minor = qual in ("m", "min", "minor")
        if not acc and not qual and note in ("A",):
            continue  # a lone "A" is usually a word/letter, not a key
        best = (n, minor)
    return best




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
    kind: str = "drum"  # drum | melodic | loop
    bpm: float = None
    key: tuple = None  # (note, is_minor)
    guessed: bool = False  # name said nothing; filed as perc
    name: str = ""  # display name: file name without the pack's shared prefix and filler words
    region: tuple = None  # (start_sec, dur_sec) when the sound is cut from a longer file
    fx: str = None  # effect rendered onto this copy (see audio.FX)


@dataclass
class ScanResult:
    hits: dict = field(default_factory=lambda: {c: [] for c in CATEGORIES})
    melodic: dict = field(default_factory=lambda: {r: [] for r in MELODIC_ORDER})
    loops: list = field(default_factory=list)
    skipped: list = field(default_factory=list)  # (rel path, reason)

    def count(self):
        return sum(len(v) for v in self.hits.values())

    def melodic_count(self):
        return sum(len(v) for v in self.melodic.values())


def natural_key(s):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


def is_junk(p):
    return any(part.startswith(".") or part == "__MACOSX" for part in p.parts)


def _drum(words):
    cat = classify_words(words)
    if cat == "hat_closed" and set(words) & OPEN_WORDS:
        cat = "hat_open"
    return cat


def scan(pack_dir, max_seconds=6.0, include_unknown=True, max_melodic_seconds=20.0,
         max_loop_seconds=60.0):
    """Walk a sample pack and sort its audio into drums, melodic one-shots and loops."""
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
        folder_words = [tokens(part) for part in reversed(p.relative_to(pack_dir).parts[:-1])]
        folder_flat = set().union(*folder_words) if folder_words else set()
        if folder_flat & SKIP_FOLDER_WORDS:
            result.skipped.append((rel, "in a MIDI/preset/project folder"))
            continue

        is_loop = bool(set(name_words) & LOOP_WORDS or folder_flat & LOOP_FOLDER_WORDS
                       or BPM_RE.search(p.stem))
        # name first, then folders nearest-first; drum names beat melodic names
        drum = _drum(name_words)
        mel = None if drum else melodic_role(name_words)
        if drum and melodic_role(name_words) == "vocal" and drum not in ("vox",):
            drum, mel = None, "vocal"  # "Vocal Riff Oh" is a vocal, not an open hat (OH)
        if not drum and not mel:
            for fw in folder_words:
                drum = _drum(fw)
                mel = None if drum else melodic_role(fw)
                if drum or mel:
                    break

        # a vocal with a key, or in a melodic folder, is a playable vocal chop - not a drum hit
        melodic_folder = bool(folder_flat & {"melodic", "melody", "melodies", "vocal", "vocals"})
        if drum == "vox" and (detect_key(p.stem) or melodic_folder or is_loop):
            drum, mel = None, "vocal"

        secs = duration_seconds(p)
        if secs is None:
            result.skipped.append((rel, "unreadable audio"))
            continue
        guessed = False
        bpm = detect_bpm(p.stem)
        key = detect_key(p.stem)

        if is_loop:
            if secs > max_loop_seconds:
                result.skipped.append((rel, f"loop too long ({secs:.0f}s)"))
            elif secs < 0.5:
                result.skipped.append((rel, "loop too short"))
            else:
                result.loops.append(Hit(p, rel, mel or drum or "loop", secs, "loop", bpm, key))
            continue
        if mel:
            if secs > max_melodic_seconds:
                result.skipped.append((rel, f"melodic file too long ({secs:.0f}s)"))
            else:
                result.melodic[mel].append(Hit(p, rel, mel, secs, "melodic", bpm, key))
            continue
        if drum is None:
            if secs > max_seconds:
                result.skipped.append((rel, f"long and unrecognised ({secs:.1f}s)"))
                continue
            if not include_unknown:
                result.skipped.append((rel, "unrecognised name"))
                continue
            drum = "perc"
            guessed = True
        if secs > max_seconds:
            if drum in ("cymbal", "fx", "vox") and secs <= max_melodic_seconds:
                pass  # long crashes, risers and vocal phrases are still one-shots
            else:
                result.skipped.append((rel, f"too long for a one-shot ({secs:.1f}s)"))
                continue
        result.hits[drum].append(Hit(p, rel, drum, secs, "drum", bpm, key, guessed))
    _display_names(result)
    return result


FILLER = {"one", "shot", "oneshot", "oneshots", "loop", "loops", "sample", "wav"}


def _split(stem):
    return [t for t in re.split(r"[\s_\-]+", stem) if t]


def _display_names(result):
    """Short names: drop the vendor prefix most files share (e.g. 'KMRBI_TSL_'), filler words
    ('one shot', 'loop') and a leading BPM number."""
    hits = [h for hs in result.hits.values() for h in hs] + \
           [h for hs in result.melodic.values() for h in hs] + result.loops
    if not hits:
        return
    toks = [_split(h.path.stem) for h in hits]
    prefix = 0
    while True:
        heads = [t[prefix].lower() for t in toks if len(t) > prefix + 1]
        if len(heads) < 0.8 * len(toks) or not heads:
            break
        top = max(set(heads), key=heads.count)
        if heads.count(top) < 0.8 * len(toks) or top.isdigit():
            break
        prefix += 1
    for h, t in zip(hits, toks):
        t = t[prefix:] if len(t) > prefix else t
        if t and t[0].isdigit() and h.bpm and int(t[0]) == int(h.bpm):
            t = t[1:]
        words = [w for w in t if w.lower() not in FILLER] or t
        h.name = " ".join(w[:1].upper() + w[1:] if w.islower() else w for w in words)
