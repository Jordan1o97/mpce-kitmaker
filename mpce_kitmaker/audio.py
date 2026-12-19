"""Audio decoding (via ffmpeg) and writing MPC-ready WAV files with slice metadata.

All audio is normalised to one format so hits can be joined into a single file:
44.1 kHz, 24-bit PCM, stereo - the same format the template kit's samples use.

The RIFF chunk writers follow Akai's MPC SDK (features/formats/wav-metadata, MIT licence):
chunks are written in MPC's own order  'fmt ' 'atem' 'slic' 'smpl' 'data'.
"""

import json
import shutil
import struct
import subprocess
import wave
from array import array

RATE = 44100
CHANNELS = 2
BYTES_PER_SAMPLE = 3  # 24-bit
FRAME_BYTES = CHANNELS * BYTES_PER_SAMPLE

AKAI_SMPL_MANUFACTURER = 0x01000047
AKAI_SMPL_PRODUCT = 0x5E


class AudioError(Exception):
    pass


def require_ffmpeg():
    for tool in ("ffmpeg", "ffprobe"):
        if shutil.which(tool) is None:
            raise AudioError(f"{tool} not found - install it with: brew install ffmpeg")


def duration_seconds(path):
    """Length of an audio file in seconds, or None if it cannot be read."""
    if path.suffix.lower() == ".wav":
        try:
            with wave.open(str(path), "rb") as w:
                return w.getnframes() / float(w.getframerate())
        except (wave.Error, EOFError, OSError):
            pass  # e.g. float or extensible WAVs on older Pythons: fall back to ffprobe
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=nw=1:nk=1", str(path)],
            capture_output=True, text=True, timeout=30)
        return float(out.stdout.strip())
    except (ValueError, subprocess.SubprocessError, OSError):
        return None


# Effects rendered onto copies of a sound for the upper quadrants of MPCe pads.
# "keep_length" effects are safe on loops (the loop must keep its length to stay in time).
FX = {
    "Verb": ("apad=pad_dur=0.7,aecho=0.8:0.7:60|120|190:0.4|0.28|0.18", False),
    "Echo": ("apad=pad_dur=0.8,aecho=0.9:0.8:230|460:0.38|0.18", False),
    "Crush": ("acrusher=bits=6:mode=log:aa=1:samples=3", True),
    "Down": ("asetrate=44100*0.7937,aresample=44100", False),
    "Up": ("asetrate=44100*1.3348,aresample=44100", False),
    "Lofi": ("highpass=f=280,lowpass=f=2600,volume=1.8", True),
    "Drive": ("volume=9dB,asoftclip=type=tanh,volume=-4dB", True),
    "Swell": ("apad=pad_dur=0.35,aecho=0.8:0.7:60|120:0.45|0.3,areverse", False),
    "Reverse": ("areverse", True),
    "Dark": ("lowpass=f=900,volume=1.5", True),
    "Air": ("highpass=f=1800,volume=2.2", True),
}
DRUM_FX = ["Verb", "Echo", "Crush", "Down", "Up", "Lofi", "Drive", "Swell"]
MELODIC_FX = ["Verb", "Echo", "Down", "Up", "Lofi", "Swell", "Dark", "Crush"]
LOOP_FX = ["Lofi", "Crush", "Reverse", "Dark", "Air", "Drive"]


def decode(path, max_seconds=None, start=None, af=None):
    """Decode any audio file to raw 44.1 kHz / 24-bit / stereo PCM bytes.

    start/max_seconds cut a region; af is an ffmpeg audio filter chain (e.g. an FX entry).
    """
    cmd = ["ffmpeg", "-v", "error", "-nostdin"]
    if start:
        cmd += ["-ss", f"{start:.4f}"]
    cmd += ["-i", str(path)]
    if max_seconds:
        cmd += ["-t", str(max_seconds)]
    if af:
        cmd += ["-af", af]
    cmd += ["-map", "0:a:0", "-f", "s24le", "-acodec", "pcm_s24le",
            "-ar", str(RATE), "-ac", str(CHANNELS), "-"]
    proc = subprocess.run(cmd, capture_output=True)
    if proc.returncode != 0 or not proc.stdout:
        raise AudioError(f"could not decode {path}: {proc.stderr.decode(errors='replace').strip()}")
    data = proc.stdout
    return data[:len(data) - len(data) % FRAME_BYTES]


def frames_of(pcm):
    return len(pcm) // FRAME_BYTES


def trim_silence(pcm, threshold_db=-60.0, tail_ms=15):
    """Drop leading silence (so position layers trigger tightly) and trailing silence."""
    n = frames_of(pcm)
    if n == 0:
        return pcm
    limit = int((2 ** 23) * (10 ** (threshold_db / 20.0)))

    def loud(i):
        off = i * FRAME_BYTES
        for c in range(CHANNELS):
            b = pcm[off + c * 3: off + c * 3 + 3]
            v = int.from_bytes(b, "little", signed=True)
            if abs(v) > limit:
                return True
        return False

    start = 0
    while start < n and not loud(start):
        start += 1
    if start >= n:
        return pcm  # all silence: keep as-is rather than produce an empty slice
    end = n - 1
    while end > start and not loud(end):
        end -= 1
    end = min(n, end + 1 + int(RATE * tail_ms / 1000))
    return pcm[start * FRAME_BYTES:end * FRAME_BYTES]


def s24_to_s16(pcm):
    """24-bit little-endian PCM -> array('h') of 16-bit samples (drops the low byte)."""
    out = bytearray(len(pcm) // 3 * 2)
    out[0::2] = pcm[1::3]
    out[1::2] = pcm[2::3]
    arr = array("h")
    arr.frombytes(bytes(out))
    return arr


# ---------------------------------------------------------------------------- RIFF chunks

def _chunk(cid, payload):
    out = cid + struct.pack("<I", len(payload)) + payload
    return out + (b"\0" if len(payload) & 1 else b"")


def make_slice(start, end, loop_start=None):
    # Field order and names exactly as MPC writes them; integers stay integers.
    return {"Start": start, "End": end, "LoopStart": start if loop_start is None else loop_start,
            "LoopMode": 0, "PulsePosition": 0, "LoopCrossfadeLength": 0,
            "LoopCrossfadeType": 0, "TailLength": 0.0, "TailLoopPosition": 0.5,
            "NumLoopRepeats": 0}


def _atem(default, slices, key):
    obj = {"defaultSlice": default, "numBars": 1, "Num slices": len(slices)}
    for i, s in enumerate(slices):
        obj[f"Slice {i}"] = s
    top = {"version": 1, "value0": obj}
    if key:
        top["value1"] = {"version": 1, "note": key[0], "scale": key[1]}
    text = json.dumps(top, indent=4).encode("utf-8")
    if len(text) & 1:
        text += b"\0"
    return _chunk(b"atem", text)


def _slic(slices):
    body = struct.pack("<HI", 1, len(slices))
    for s in slices:
        body += struct.pack("<IIIH", s["Start"], s["End"], s["LoopStart"], s["LoopMode"])
    return _chunk(b"slic", body)


def _smpl(root, default):
    hdr = struct.pack("<iiiIiIiii", AKAI_SMPL_MANUFACTURER, AKAI_SMPL_PRODUCT,
                      1000000000 // RATE, root, 0, 0, 0, 0, 0)
    start, end = default["Start"], default["End"]
    akai = struct.pack("<BBBbbbHHHHHHhIHff", 3, 0, root & 0xFF, 0, 0, 0, 0, 0,
                       start & 0xFFFF, start >> 16, end & 0xFFFF, end >> 16, 0,
                       default["LoopCrossfadeLength"] & 0xFFFFFFFF, default["LoopCrossfadeType"],
                       default["TailLength"], default["TailLoopPosition"])
    return _chunk(b"smpl", hdr + akai)


def _meta(tempo):
    return _chunk(b"meta", struct.pack("<I", int(round(tempo * 1000))))


def _write(path, data, slices, key, root, tempo):
    total = frames_of(data)
    default = make_slice(0, max(0, total - 1), 0)
    fmt = struct.pack("<HHIIHH", 1, CHANNELS, RATE, RATE * FRAME_BYTES, FRAME_BYTES,
                      BYTES_PER_SAMPLE * 8)
    body = b"WAVE" + _chunk(b"fmt ", fmt) + _atem(default, slices, key)
    if slices:
        body += _slic(slices)
    body += _smpl(root, default)
    if tempo:
        body += _meta(tempo)
    body += _chunk(b"data", data)
    with open(path, "wb") as f:
        f.write(b"RIFF" + struct.pack("<I", len(body)) + body)
    return total


def write_sliced_wav(path, hits, key=("C", "Chromatic"), root=60, tempo=None):
    """Join raw PCM hits into one WAV whose slices are the individual hits.

    With a single hit no slices are written (the pad plays the whole file). Layout mirrors
    MPC's own files: the sample region ends at frames-1 and the last slice ends at frames.
    Returns the total frame count.
    """
    slices, pos = [], 0
    if len(hits) > 1:
        for pcm in hits:
            n = frames_of(pcm)
            slices.append(make_slice(pos, pos + n))
            pos += n
    return _write(path, b"".join(hits), slices, key, root, tempo)


def write_loop_wav(path, pcm, num_slices, tempo=None, key=None, root=60):
    """A loop chopped into equal slices (beats/steps when the loop is whole bars)."""
    total = frames_of(pcm)
    bounds = [round(i * total / num_slices) for i in range(num_slices + 1)]
    slices = [make_slice(bounds[i], bounds[i + 1]) for i in range(num_slices)]
    return _write(path, pcm, slices, key, root, tempo)


def write_plain_wav(path, pcm):
    fmt = struct.pack("<HHIIHH", 1, CHANNELS, RATE, RATE * FRAME_BYTES, FRAME_BYTES,
                      BYTES_PER_SAMPLE * 8)
    body = b"WAVE" + _chunk(b"fmt ", fmt) + _chunk(b"data", pcm)
    with open(path, "wb") as f:
        f.write(b"RIFF" + struct.pack("<I", len(body)) + body)
