<p align="center">
  <img src="docs/banner.svg" alt="mpce-kitmaker: sample pack in, MPCe expansion out" width="100%">
</p>

<p align="center">
  <img src="https://img.shields.io/badge/MPC-Live%20III%20%7C%20XL-ff3b30" alt="MPC Live III and XL">
  <img src="https://img.shields.io/badge/Python-3.9%2B-3776ab" alt="Python 3.9+">
  <img src="https://img.shields.io/badge/dependencies-ffmpeg%20only-2ea043" alt="Only needs ffmpeg">
  <img src="https://img.shields.io/badge/AI%20agents-ready-a53dff" alt="Ready for AI agents">
  <img src="https://img.shields.io/badge/license-MIT-lightgrey" alt="MIT license">
</p>

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="#let-an-ai-do-it">Let an AI do it</a> ·
  <a href="#what-you-get">What you get</a> ·
  <a href="#options">Options</a> ·
  <a href="#troubleshooting">Troubleshooting</a>
</p>

Point this command-line tool at a folder of samples. It sorts the drums, one-shots, vocals and
loops, builds **MPCe kits** from them, and writes an expansion folder you can copy to your MPC.
MPCe pads sense *where* you hit them, so one pad can hold four sounds and blend between them.

<p align="center">
  <img src="docs/pad-layout.svg" alt="A preset has loops on the top row, one-shots and vocals below, and drums on the bottom two rows. Each pad blends four corners: two clean sounds at the bottom and effected versions at the top." width="100%">
</p>

## Quick start

**You need:**

- A Mac or Linux computer with Python 3.9+ and `ffmpeg` (`brew install ffmpeg`)
- An MPC Live III or MPC XL on firmware 3.11 or later
- At least one MPCe kit you own, such as Akai's *MPCe Expressive Kits*. The tool learns its pad
  designs from it.

**1. Get the tool**

```sh
git clone https://github.com/Jordan1o97/mpce-kitmaker.git
cd mpce-kitmaker
```

**2. Teach it (once).** Put your MPCe kits in `~/Music/MPC/packs/`, then run:

```sh
./mpce-kitmaker learn
```

**3. Preview a pack.** This shows how the sounds will be sorted, without writing anything:

```sh
./mpce-kitmaker scan ~/Samples/"My Pack"
```

**4. Build it**

```sh
./mpce-kitmaker build ~/Samples/"My Pack" -t "My Pack" -m "Your Name" --cover art.png
```

**5. Put it on your MPC.** Copy the finished folder from `~/Music/MPC/Expansions/` into a folder
called `Expansions` on your SD card or drive. Or let the tool copy it, replacing `MPC_SD` with
your drive's name:

```sh
./mpce-kitmaker build ~/Samples/"My Pack" -t "My Pack" -m "Your Name" --force --install-to /Volumes/MPC_SD
```

Eject the drive, plug it into the MPC, and look for the pack in the expansions browser.

> [!TIP]
> Got a whole folder of packs? `./mpce-kitmaker build-all ~/Samples` turns each one into its own
> expansion.

## Let an AI do it

The tool is made to be driven by an AI agent that can run commands on your computer, such as
Claude Code, Codex or Cursor. A chat website on its own can't reach your files.

Open the agent in this folder and paste this, changing the parts in brackets:

```text
Read CLAUDE.md, then run `./mpce-kitmaker guide --json` and follow its steps in order.

Turn this sample pack into an MPCe expansion: [path to the pack]
Title: [name]   Made by: [maker]   Cover image: [path, or "none"]

Scan it first and tell me what you found, including anything flagged, before you build.
After building, tell me which kits were made and whether validation passed.
Don't change my sample pack. Don't copy to or erase any drive unless I name it.
```

Then ask for changes in plain words:

| You say | The agent uses |
| --- | --- |
| "Put it on my SD card called MPC SD" | `--install-to "/Volumes/MPC SD"` |
| "Give me different pad designs" | `--seed 2 --force` |
| "Make every synth playable across the pads" | `--instruments all` |
| "Leave the drums out of the presets" | `--drums light` |
| "Only the 16-pad kits, not the big groups" | `--mode presets` |

<details>
<summary><b>How agents and scripts talk to it</b></summary>

- `guide --json` returns the workflow, decision rules, hard limits and a live check of the machine.
- `learn`, `library`, `scan`, `build` and `build-all` accept `--json` too. Each prints one JSON
  object to stdout and sends progress to stderr.
- Errors exit with code 1 and print `{"ok": false, "error": "..."}`.
- `scan --json` lists `issues`, each with a suggested fix, and the kits it `plan`s to make.
- A build worked if `ok` is true and `validation.errors` is empty.

[CLAUDE.md](CLAUDE.md) has the full instructions. [AGENTS.md](AGENTS.md) points other agents to it.

</details>

## What you get

| Folder | What's inside |
| --- | --- |
| **MPCe Kits** | 16-pad presets, about one per song in the pack (loops that share a tempo and key) |
| **MPCe Instruments** | One bass, 808 or synth pad sound, playable in a scale across 16 pads |
| **MPCe Groups** | Every sound of one type in a single kit: all drums, vocals, melodic loops and so on, up to 128 pads |
| **One Shots** and **Loops** | The loose sounds, named for the MPC browser |

You also get cover art and an audio preview for every kit. A song preset's preview is its main
loop with a simple beat.

**Extra drums.** Drum loops are chopped into single hits and sorted by sound, so kits aren't
limited to the pack's one-shots.

**Packs short on drums.** With fewer than 24 drum one-shots, or fewer than 4 kicks, snares/claps
or hats, the pack is flagged. Its presets then use percussion, bass, one-shots, vocals and loops,
and one *Drums & Perc* kit holds the drums. Use `--drums full` to put drums on every preset anyway.

### Pad colours

These follow the colours in Akai's own MPCe kits.

| | Sound | | Sound |
| :-: | --- | :-: | --- |
| 🔴 | Kick | 🔵 | Percussion, vocals, toms, rims, 808s |
| 🟡 | Snare, clap, synth | 🟢 | Bass |
| 🟠 | Hats, cymbals | 🟣 | Loops, FX |

## Options

| Option | Default | What it does |
| --- | --- | --- |
| `-t`, `-m` | folder name | Title and maker shown on the MPC |
| `--cover FILE` | pack art | Cover image; one is generated if the pack has none |
| `--mode` | `full` | `presets`, `groups`, or `full` for both |
| `--drums` | `auto` | `full` puts drums on every preset, `light` leaves them out |
| `--instruments all` | `auto` | Makes playable instruments from every melodic one-shot |
| `--seed X` | the title | Picks different pad designs |
| `--install-to DRIVE` | | Copies the result to a drive's `Expansions` folder |
| `-f`, `--force` | | Replaces an earlier build |

<details>
<summary><b>More options</b></summary>

| Option | Default | What it does |
| --- | --- | --- |
| `--genre G` | guessed | Kit name prefix, e.g. `Trap` |
| `--skip TYPE` | | Leaves out `preset`, `instrument` or `group` kits (repeatable) |
| `--add TYPE` | | Also builds single-type `drum`, `melodic` or `loop` 16-pad kits |
| `--max-kits N` | 24 | Limits each kit type. Presets can go higher, to cover every song |
| `--max-instruments N` | 12 | Limits playable instruments |
| `--max-seconds N` | 6 | Longest drum one-shot to accept |
| `--no-chop` | | Doesn't cut hits out of drum loops |
| `--fx off` | on | Bypasses the kit effects learned from your MPCe kits |
| `--strict-names` | | Skips files whose names don't say what they are |
| `--no-oneshots`, `--no-previews`, `--no-trim` | | Turns off loose sounds, previews or silence trimming |
| `--identifier ID` | `personal.<maker>.<title>` | Keep this the same when you update a pack |
| `--xpn` | | Also packages a `.xpn` for the MPC desktop software |
| `-o DIR` | `~/Music/MPC/Expansions` | Where builds go |

Run `./mpce-kitmaker build --help` for the full list.

</details>

## How it works

```mermaid
flowchart LR
    A[MPCe kits you own] -->|learn| B[(Pad recipes)]
    C[Sample pack] -->|scan| D[Sorted sounds]
    B --> E[build]
    D --> E
    E --> F[Validated expansion]
    F --> G[Your MPC]
```

1. **Learn** reads your MPCe kits and saves each pad's design as a *recipe*: position mapping,
   layers, envelopes, filters and effects, with the samples taken out.
2. **Scan** sorts files by their names and folders, and reads tempo and key where they're given
   (`90bpm`, `Am`, `F# min`).
3. **Build** picks a recipe for each pad at random, fills it with the pack's sounds, and
   prefers one-shots in the song's key. The same title gives the same choices every time.
4. **Validate** checks the result with Akai's own expansion checker.

## Troubleshooting

| Problem | Try this |
| --- | --- |
| The pack doesn't show up on the MPC | Check it's at `Expansions/<pack folder>` on the drive, then restart the MPC |
| The MPC can't use the drive | Use exFAT. Mac formats aren't suitable. Reformatting erases the drive |
| Errors while copying to an SD card | Try another card reader or adapter before blaming the card |
| Sounds landed in the wrong place | Run `scan -v`. Sorting depends on file names |
| Loops don't follow the tempo | The file name needs a tempo, such as `Groove 92bpm` |
| Python or XML error | Run `./mpce-kitmaker`, which finds a working Python for you |

## Good to know

- **Corner positions come from studying Akai's kits**, because Akai doesn't document them. If the
  effects are on the bottom of your pads instead of the top, please open an issue.
- **Chopped drums are sorted by sound**, so a few may land in the wrong group.
- **Your recipe library stays on your computer.** It comes from kits you bought, so don't share it.
  Only use samples you have the rights to.

## Credits

Built on Akai's MIT-licensed [MPC SDK](https://github.com/inmusic-software/mpc-sdk), whose
checker is included unchanged. This is an independent project, not affiliated with or endorsed by
Akai Professional or inMusic. Released under the [MIT license](LICENSE).
