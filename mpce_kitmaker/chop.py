"""Chop drum and percussion loops into single hits and sort them into kick / snare / hat / perc.

Most packs have far more drum sounds inside their loops than as one-shots. This finds the hits
(onsets) in each drum loop, measures each one (low-end weight, noisiness, decay) and keeps a
few of the most different hits per loop and type. Pure Python on a mono 11 kHz copy.
"""

import math
import subprocess
from array import array
from dataclasses import replace

from .scan import CATEGORIES

SR = 22050
WIN = 256                     # ~11.6 ms analysis windows
MAX_LEN = {"kick": 0.45, "snare": 0.4, "clap": 0.4, "hat_closed": 0.14, "hat_open": 0.5,
           "perc": 0.35}
LP_A = 1 - math.exp(-2 * math.pi * 150 / SR)   # one-pole low-pass at 150 Hz
MID_A = 1 - math.exp(-2 * math.pi * 1500 / SR)  # and at 1.5 kHz


def _mono(path, max_seconds=60):
    proc = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-i", str(path), "-t", str(max_seconds),
                           "-ac", "1", "-ar", str(SR), "-f", "s16le", "-"], capture_output=True)
    a = array("h")
    data = proc.stdout
    a.frombytes(data[:len(data) - len(data) % 2])
    return a


def features(x, start, end):
    """(low, body, zcr, decay): energy share below 150 Hz, share 150 Hz-1.5 kHz, zero-crossing
    rate and how much is still ringing at 120-250 ms, for the hit starting at x[start]."""
    seg = x[start:min(end, start + int(0.08 * SR))]
    if len(seg) < 64:
        return None
    y = m = 0.0
    low = mid = tot = 0.0
    zc = 0
    prev = seg[0]
    for s in seg:
        y += LP_A * (s - y)
        m += MID_A * (s - m)
        low += y * y
        mid += (m - y) * (m - y)
        tot += s * s
        if (s >= 0) != (prev >= 0):
            zc += 1
        prev = s
    if tot <= 0:
        return None
    n_head = int(0.04 * SR)
    head = sum(s * s for s in x[start:start + n_head]) / n_head
    t0, t1 = start + int(0.12 * SR), min(end, start + int(0.25 * SR))
    tail = sum(s * s for s in x[t0:t1]) / max(1, t1 - t0) if t1 > t0 else 0.0
    return low / tot, mid / tot, zc / len(seg), min(4.0, tail / head) if head > 0 else 0.0


def classify(f):
    low, body, zcr, decay = f
    if low > 0.42 and zcr < 0.04:
        return "kick"
    if low < 0.06 and body < 0.16 and zcr > 0.13:
        return "hat_open" if decay > 0.12 else "hat_closed"
    if body > 0.12 and low < 0.4 and zcr > 0.04:
        return "snare"
    return "perc"


def onsets(x):
    n = len(x) // WIN
    if n < 4:
        return []
    e = [sum(s * s for s in x[i * WIN:(i + 1) * WIN]) / WIN for i in range(n)]
    peak = max(e) or 1.0
    found, last = [], -99
    for i in range(1, n):
        prev = sum(e[max(0, i - 6):i]) / max(1, min(6, i))
        if e[i] > peak * 0.004 and e[i] > 2.5 * prev + peak * 0.0005 and i - last >= 6:
            found.append(i * WIN)
            last = i
    return found


def chop_loop(hit, per_type=3):
    """Hits found in one drum loop: [(category, start_sec, dur_sec, features, loudness)]."""
    x = _mono(hit.path)
    ons = onsets(x)
    found = []
    for k, start in enumerate(ons):
        end = ons[k + 1] if k + 1 < len(ons) else len(x)
        f = features(x, start, end)
        if f is None:
            continue
        cat = classify(f)
        dur = min(MAX_LEN[cat], (end - start) / SR - 0.003)
        if dur < 0.06:
            continue
        loud = sum(s * s for s in x[start:start + int(0.03 * SR)])
        found.append((cat, max(0.0, start / SR - 0.003), dur, f, loud))
    keep = []
    for cat in MAX_LEN:
        cands = sorted([h for h in found if h[0] == cat], key=lambda h: -h[4])
        chosen = []
        limit = per_type * 2 if cat.startswith("hat") else per_type  # hats are scarce in loops
        for c in cands:  # loudest first, then the most different from those already kept
            if all(sum((a - b) ** 2 for a, b in zip(c[3], o[3])) > 0.002 for o in chosen):
                chosen.append(c)
            if len(chosen) >= limit:
                break
        keep += chosen
    return keep


def chop_drum_loops(loops, per_type=3, limit=40, log=lambda m: None):
    """New drum Hits cut from drum/percussion loops, by category."""
    out = {}
    drum_loops = [h for h in loops if h.category in CATEGORIES or h.category == "loop"]
    for h in drum_loops[:limit]:
        try:
            hits = chop_loop(h, per_type)
        except Exception as e:  # noqa: BLE001 - a bad loop shouldn't stop the build
            log(f"  could not chop {h.rel}: {e}")
            continue
        counts = {}
        for cat, start, dur, _, _ in hits:
            counts[cat] = counts.get(cat, 0) + 1
            label = CATEGORIES[cat][0]
            out.setdefault(cat, []).append(replace(
                h, category=cat, kind="drum", seconds=dur, region=(start, dur), bpm=None, key=None,
                name=f"{label} Chop {h.name} {counts[cat]}"))
    return out
