# mpce-kitmaker: notes for AI agents

This CLI turns sample packs into Akai MPC expansions of MPCe kits. MPCe kits respond to where
a pad is struck, on the MPC Live III and XL.

## Start here

```sh
./mpce-kitmaker guide --json
```

This prints the workflow steps, decision rules and "never" list. It also checks this machine
live: ffmpeg, Python XML support, and whether the recipe library exists or is stale. Follow
its steps in order:

1. `guide --json`: continue only when `status.ready` is true. If `library.exists` is false or
   `library.stale` is true, go to step 2.
2. `learn --json`: (re)build the pad-recipe library from the MPCe kits the user owns.
3. `scan <pack> --json`: read `issues` (each has `detail` + `suggest`) and `plan`.
4. Choose options from the guide's `rules`. The default `--mode full` builds blended
   16-pad presets plus all-of-a-type groups. If the pack has no art, ask the user for an
   image and pass `--cover`. Keep that image outside the pack folder. If scan flags
   `drum_light`, tell the user it's recommended to pair the pack with a drum pack; the default
   `--drums auto` builds melodic & percussion presets plus one Drums & Perc kit.
5. `build <pack> -t "<Title>" -m "<Manufacturer>" --json`, or `build-all <folder> --json`.
   Success means `ok` is true and `validation.errors` is empty.
6. Install to a drive (`--install-to /Volumes/<DRIVE>`) only when the user asks and names the
   drive.

## Running commands

- Always run commands through `./mpce-kitmaker`, never `python3 -m mpce_kitmaker`. The
  launcher picks a Python whose XML parser works; Homebrew 3.14/3.15 has a broken pyexpat.
- With `--json`, stdout holds exactly one JSON object and progress goes to stderr. Errors
  exit with code 1 and print `{"ok": false, "error": "..."}`.
- Expansions are written to `~/Music/MPC/Expansions/<identifier>/` by default.

## Never

- Never commit, upload or share the recipe library (`~/Music/MPC/library`), packs, templates,
  generated kits or audio. They come from commercial content; `.gitignore` covers them.
- Never modify files inside a user's sample pack. Suggest renames instead and ask first.
- Never write to or delete from an MPC drive the user didn't name.

## Code

- Python 3.9+, standard library only. Audio decoding uses `ffmpeg`.
- Main files:
  - `scan.py`: sorts files by name into drums, melodic or loops; reads BPM and key.
  - `library.py`: learns and picks recipes.
  - `build.py`: plans and writes each kit type.
  - `template.py`: `.xtd` input/output; `fill_recipe`.
  - `audio.py`: WAV slice metadata.
  - `guide.py`: workflow, status and diagnosis.
  - `cli.py`: command-line interface.
- `vendor/make_xpn.py` is Akai's validator from their MPC SDK. Keep it unmodified.
- Tests: `/usr/bin/python3 -m unittest discover -s tests`. A build test needs ffmpeg and a
  recipe library.
- After changing the output format, build the test pack and run Akai's
  `make_xpn.py --check --strict` (`build` runs it automatically). Ask the user to confirm on
  hardware: the meaning of the MPCe layer fields comes from reverse-engineering Akai's kits,
  and Akai doesn't document them.
