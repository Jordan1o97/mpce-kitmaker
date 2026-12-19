# mpce-kitmaker

Turn any drum sample pack into an **Akai MPC expansion full of MPCe kits**: kits whose pads
play different hits depending on *where* you strike them, on the position-sensing pads of the
MPC Live III and MPC XL.

Point it at a folder of one-shots. It sorts them into kicks, snares, hats and so on, builds as
many 16-pad MPCe kits as the pack can fill, and writes a ready-to-copy expansion folder. Copy
that folder to `/Expansions/` on your SD card or USB drive and it shows up in the MPC browser
with its cover art.

```
mpce-kitmaker build ~/Samples/"Dusty Drums Vol 2" --install-to /Volumes/MPC_SD
```

## How it works

An MPCe kit (as saved by MPC 3.7+) gives each pad **8 sample layers that crossfade by finger
position**. Each layer plays one *slice* of a single WAV on that pad. This tool copies that
structure from a real MPCe kit (the *template*) and pours your samples into it:

1. **Scan.** Find every one-shot in the pack (wav, aif, flac, mp3, ogg, m4a). Classify each by
   its file and folder names (kick, snare, clap, closed or open hat, rim, perc, shaker, tom,
   cymbal, 808, FX, vox). Loops, melodic one-shots and junk files are skipped.
2. **Slice.** For each pad, join up to 8 hits of one category into one 44.1 kHz / 24-bit WAV.
   Slice markers are written into the file in MPC's own format (`atem` / `slic` / `smpl`
   chunks, per Akai's MPC SDK).
3. **Map.** Clone the template's MPCe pad for every pad and point its 8 position layers at the
   8 slices. With 16 hits per pad (`--hits-per-pad 16`), each position round-robins between
   2 hits. Hats share a mute group, so an open hat is choked by a closed one.
4. **Package.** Write `.xtd` drum tracks with `_[TrackData]` sample folders and audition
   previews. Optionally add every one-shot in a separate folder, named for MPC's tag browser.
   Add cover art (the pack's own, or a generated badge) and `Expansion.xml`. Then validate
   with Akai's own checker.

### Pad layout (bank A)

| | 1 | 2 | 3 | 4 |
| --- | --- | --- | --- | --- |
| **A13–A16** | Cymbal | 808 | FX | Vox |
| **A09–A12** | Perc | Perc | Shaker | Tom |
| **A05–A08** | Closed Hat | Closed Hat | Open Hat | Rim |
| **A01–A04** | Kick | Kick | Snare | Clap |

When a pack has none of a category, that pad falls back to a related one (Clap uses Snare,
Rim uses Perc, 808 uses Kick, and so on). It stays empty only if nothing fits.

## Requirements

- macOS or Linux, Python 3.9+ (standard library only)
- `ffmpeg` (`brew install ffmpeg`)
- An **MPCe template**: a drum track (`.xtd`) saved from an MPCe kit on your MPC, or the MPCe
  kit from an expansion you own. Put it in `~/Music/MPC/templates/`, set `$MPCE_TEMPLATE`, or
  pass `--template`. Templates are not included in this repo: they belong to whoever made them.
- MPC 3.11 or later to load expansion folders on standalone.

## Install

```sh
git clone https://github.com/Jordan1o97/mpce-kitmaker.git
cd mpce-kitmaker
./mpce-kitmaker --help            # run in place
# or: pipx install .   /   pip install --user .
```

## Usage

```sh
# Preview how a pack will be sorted. Writes nothing.
mpce-kitmaker scan ~/Samples/MyPack -v

# See which template pad is used as the MPCe model
mpce-kitmaker template

# Build into ~/Music/MPC/Expansions/<identifier>/
mpce-kitmaker build ~/Samples/MyPack --title "My Pack" --manufacturer "Jordan"

# Build and copy straight to the MPC's SD card
mpce-kitmaker build ~/Samples/MyPack --install-to /Volumes/MPC_SD

# Also make a .xpn for drag-and-drop install on MPC desktop
mpce-kitmaker build ~/Samples/MyPack --xpn
```

Useful options:

| Option | Default | |
| --- | --- | --- |
| `--hits-per-pad N` | 8 | Hits per pad. 8 gives one per position layer; 16 adds round robin |
| `--max-kits N` | 24 | Cap on kits built |
| `--max-seconds S` | 6 | Longer files are treated as loops and skipped |
| `--strict-names` | off | Skip files whose names don't say what they are (default: treat them as perc) |
| `--fx on` | off | Keep the template's insert-effect chain active (off = present but bypassed) |
| `--no-oneshots` | | Leave out the loose one-shot folder |
| `--no-previews` | | Skip rendering kit audition MP3s |
| `--no-trim` | | Keep leading and trailing silence on hits |
| `--identifier` | `personal.<manufacturer>.<title>` | Must stay the same across versions of a pack |
| `--force` | | Replace an existing build |

## Output

```
personal.jordan.mypack/
├── Expansion.xml
├── Expansion.png
├── MPCe Kits/
│   ├── Kit-MPCe-My Pack 01.xtd
│   ├── Kit-MPCe-My Pack 01_[TrackData]/   one sliced WAV per pad
│   └── [Previews]/Kit-MPCe-My Pack 01.xtd.mp3
└── One Shots/
    ├── Kick/Kick-My Pack-Hard 01.wav
    └── ...
```

## Notes and limits

- Akai hasn't published what each `layerCrossfade` mode means or exactly which layer sits
  where on the pad surface. This tool reuses the template pad's settings unchanged, so new
  kits respond like the template kit. Load your first build and check it feels right.
- Pads use the template's MPCe pad model as-is, including its envelope, filter and mixer
  settings. Change the model with `--archetype-pad`.
- Classification is name-based. Run `scan -v` first on oddly named packs.
- Only use sample packs you have the rights to.

Built from the specs in Akai's [MPC SDK](https://github.com/inmusic-software/mpc-sdk) (MIT).
`mpce_kitmaker/vendor/make_xpn.py` is copied from it unchanged.
