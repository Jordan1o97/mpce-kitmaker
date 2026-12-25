# mpce-kitmaker

Turn any sample pack into an **Akai MPC expansion full of MPCe kits**: kits whose pads play
different sounds depending on *where* you strike them, on the position-sensing pads of the
MPC Live III and MPC XL.

Point it at a pack: drums, melodic one-shots, loops, or all three. It builds every kind of
MPCe kit the pack can fill and writes one ready-to-copy expansion folder. Copy that folder to
`/Expansions/` on your SD card or USB drive and it shows up in the MPC browser with its
cover art.

```sh
mpce-kitmaker learn                                   # once: learn pad designs from MPCe kits you own
mpce-kitmaker build ~/Samples/"Dusty Drums Vol 2" --install-to /Volumes/MPC_SD
mpce-kitmaker build-all ~/Samples                     # every pack folder -> its own expansion
```

## How it works

### 1. Learn: a library of MPCe pad recipes

`learn` reads the MPCe drum tracks (`.xtd`) you already own and stores every pad as a
**recipe**, with its samples taken out. Sources include Akai's *MPCe Expressive Kits*, Akai's
*MPCe Empty Template Kits*, and MPCe kits from third-party expansions.

A recipe keeps the pad's whole design:

- the X/Y mod links (position → layer crossfade, filter, tune, …)
- articulations, layer crossfade mode, and per-layer tuning, velocity and level
- envelopes and filters
- pad effects

Each recipe is tagged with the kind of sound it was made for: kick, snare, open hat, keys,
guitar, sub bass, texture, loop, loop slices, and so on.

Whole kits are kept as **skeletons** too, so new kits inherit a real program FX chain, mixer
and Q-links. The scales of tuned instrument kits (Sub Bass, Textures) are kept as well.

The library lives at `~/Music/MPC/library/recipes.json.gz`. It is derived from other people's
content, so **it stays on your machine**: it's gitignored, and the tool never uploads or
packages it. Only kits that respond to pad position are learned from (X, Y, distance from
centre, or X/Y articulations).

### 2. Scan

Every audio file in the pack (wav, aif, flac, mp3, ogg, m4a) is sorted by its file and folder
names:

- **Drum one-shots**: kick, snare, clap, closed or open hat, rim, perc, shaker, tom, cymbal,
  808, FX, vox.
- **Melodic one-shots**: keys/chords, pads/textures, bass, synth, guitar, orchestral, bells.
- **Loops**: BPM and key are read from the name when present (`90bpm`, `Loop 128 Am`,
  `Pad Bbm`, `Keys_F#_min`).

### 3. Build: a random recipe for every pad

Each pad gets a **random recipe for its role**, weighted by how often that design is used, so
every kit plays a little differently. MPCe (position-responsive) recipes are always preferred.
A recipe says how many sounds it needs: 1 for an 808 tuned four ways, 4 for an X/Y blend of
four hats, 8 for a round-robin kit. The pack's sounds are poured into its layers. Choices are
seeded from the title, so a rebuild comes out the same; change it with `--seed`.

`--mode` picks what gets built. The default, **`full`**, builds presets and groups:

| Folder | Mode | What's in it |
| --- | --- | --- |
| `MPCe Kits/` | presets | 16-pad MPCe kits, one per song in the pack (loops at the same BPM and key). **Rows 1–2:** drums and percussion, bass included. Each pad has two different drums on its bottom corners and the same two with an effect (verb, echo, crush, pitch, lo-fi, drive, swell) on its top corners. **Row 3:** one-shots and vocals, in the song's key when the pack has a match, dry on the bottom corners with effected or pitched copies on top. **Row 4:** melodies. The main loop puts clean, filtered, crushed and reversed versions on its four corners, all warped. Then a second loop and two X/Y slice pads. The preview is the main loop with a simple beat from the kit's kick, snare and hat <br>**Drum-light packs** (fewer than 24 drum one-shots, or fewer than 4 kicks, snares/claps or hats) are flagged with a recommendation, and by default (`--drums auto`) their presets leave the drums out: **row 1** percussion plus bass, **rows 2–3** one-shots and vocals, **row 4** loops, with a percussion groove in the preview. One extra **Drums & Perc** kit holds every drum and percussion sound, the pack's own one-shots first. `--drums full` puts drums on every preset anyway |
| `MPCe Instruments/` | presets | One bass, 808 or pad sound played up a minor or major scale across 16 pads (like Akai's Sub Bass and Textures) |
| `MPCe Groups/` | groups | One kit per type holding *every* sound: All Drums, All One Shots, All Vocals, All Drum Loops, All Melodic Loops, All Vocal Loops, All FX Loops. Up to 128 pads (banks A–H) per kit |
| `One Shots/`, `Loops/` | always | Every sound, named for MPC's tag browser. Packs with more than 300 loops get `Drum Loops/`, `Melodic Loops/`, `Vocal Loops/` and `FX Loops/` instead |

Drum loops are also **chopped into single hits** (sorted into kick, snare, hat and perc by
sound), so presets get many more drum sounds than the pack's one-shots alone. Turn this off
with `--no-chop`. The chopped hits also get their own "All Drum Chops" group.

Use `--mode presets` or `--mode groups` for just one half. `--add drum|melodic|loop` adds
single-type 16-pad kits as well.

**Pad colours** follow Akai's colour code, learned from your MPCe kits:

| Sound | Colour |
| --- | --- |
| Kicks | Red |
| Snares and claps | Yellow |
| Hats and cymbals | Orange |
| Perc | Light blue |
| Toms, rims and 808s | Teal |
| Keys | Cyan |
| Synth | Yellow-green |
| Pads | Pink |
| Vocals | Blue |
| FX | Magenta |
| Bass | Green |
| Loops | Purple |

Kit names follow Akai's pattern, `<Genre>-Kit-MPCe-<Pack> 01`. The genre is guessed from the
title (Trap, Lofi, House, …) or set with `--genre`.

### Drum pad layout for `--add drum` kits (bank A)

| | 1 | 2 | 3 | 4 |
| --- | --- | --- | --- | --- |
| **A13–A16** | Cymbal | 808 | FX | Vox |
| **A09–A12** | Perc | Perc | Shaker | Tom |
| **A05–A08** | Closed Hat | Closed Hat | Open Hat | Rim |
| **A01–A04** | Kick | Kick | Snare | Clap |

When a pack has none of a category, that pad falls back to a related one (Clap uses Snare,
Rim uses Perc, 808 uses Kick, and so on). Hats share a mute group, so an open hat is choked by
a closed one.

### 4. Package

Sounds are written as 44.1 kHz / 24-bit WAVs with MPC slice metadata (`atem` / `slic` /
`smpl`, per Akai's MPC SDK). The tool then adds:

- audition previews in `[Previews]`
- cover art: the pack's own, or a generated badge
- `Expansion.xml`

Finally the whole folder is validated with Akai's own checker.

## Requirements

- macOS or Linux, Python 3.9+ (standard library only)
- `ffmpeg` (`brew install ffmpeg`)
- MPCe kits you own to learn from, in `~/Music/MPC/packs/` or `~/Music/MPC/templates/` (or
  pass folders to `learn`). The more you own, the more varied your kits.
- MPC 3.11 or later to load expansion folders on standalone; a Live III or XL for MPCe.

## Install

```sh
git clone https://github.com/Jordan1o97/mpce-kitmaker.git
cd mpce-kitmaker
./mpce-kitmaker --help            # run in place (picks a Python with working XML support)
```

## Usage

```sh
mpce-kitmaker guide                       # recommended workflow + checks of this machine
mpce-kitmaker learn [folders...]          # build or refresh the recipe library
mpce-kitmaker library -v                  # what's in it

mpce-kitmaker scan ~/Samples/MyPack -v    # how a pack will be sorted and which kits it makes
mpce-kitmaker build ~/Samples/MyPack --title "My Pack" --manufacturer "Jordan"
mpce-kitmaker build ~/Samples/MyPack --install-to /Volumes/MPC_SD --xpn
mpce-kitmaker build-all ~/Samples/Packs   # one expansion per sub-folder; skips ones that are already expansions
```

**For AI agents and scripts:** start with `mpce-kitmaker guide --json`, which gives the
steps, decision rules and this machine's status. `learn`, `library`, `scan`, `build` and
`build-all` all take `--json` and print one JSON object on stdout, with progress on stderr.
`scan --json` also lists `issues` with suggested options. See [CLAUDE.md](CLAUDE.md).

Useful options (for `build` and `build-all`):

| Option | Default | |
| --- | --- | --- |
| `--seed X` | title | Different random recipe choices |
| `--genre G` | guessed | Kit name prefix, e.g. `Trap` |
| `--mode M` | `full` | `full`, `presets` or `groups` |
| `--skip TYPE` | | Leave out `preset`, `instrument` or `group` kits (repeatable) |
| `--add TYPE` | | Also build single-type `drum`, `melodic` or `loop` 16-pad kits |
| `--cover FILE` | pack art | Cover image. If the pack has none, a badge is generated |
| `--instruments all` | `auto` | Make tuned 16-pad kits from every melodic sound, not just bass, 808 and pads |
| `--max-kits N` | 24 | Cap per kit type |
| `--fx off` | on | Bypass the program insert effects inherited from the learned kit |
| `--strict-names` | off | Skip files whose names don't say what they are (default: treat them as perc) |
| `--no-oneshots` / `--no-previews` / `--no-trim` | | |
| `--identifier` | `personal.<manufacturer>.<title>` | Must stay the same across versions of a pack |
| `-o DIR` | `~/Music/MPC/Expansions` | Output folder |
| `--force` | | Replace an existing build |

## Notes and limits

- Classification is name-based. Run `scan -v` first on oddly named packs.
- Tuned instrument kits assume the sound is pitched at its key's root (C if there's no key in
  the name).
- Loop pads warp to the BPM in the file name. Loops without one play unwarped.
- Only use sample packs and kits you have the rights to.

Built from the specs in Akai's [MPC SDK](https://github.com/inmusic-software/mpc-sdk) (MIT).
`mpce_kitmaker/vendor/make_xpn.py` is copied from it unchanged.
