"""mpce-kitmaker: turn sample packs into MPC expansions of MPCe kits.

First run `learn` once to build your pad-recipe library from MPCe kits you own; then `build`
a pack, or `build-all` a folder of packs (one expansion each).
"""

import argparse
import contextlib
import json
import sys
from pathlib import Path

from . import __version__, audio, guide, library
from .build import EXTRA_TYPES, MODES, BuildError, Options, build, install, package_xpn, plan
from .scan import CATEGORIES, MELODIC_LABELS, scan
from .template import TemplateError

DEFAULT_OUT = Path.home() / "Music" / "MPC" / "Expansions"
KIT_TYPES = ("preset", "instrument", "group", "drum", "melodic", "loop")


def _scan(pack, args, quiet=False):
    if not Path(pack).is_dir():
        raise BuildError(f"{pack} is not a folder")
    if not quiet:
        print(f"Scanning {pack} ...")
    return scan(pack, max_seconds=args.max_seconds, include_unknown=not args.strict_names)


def _print_scan(result, verbose=False):
    print(f"\nDrum one-shots: {result.count()}")
    for cat, hits in result.hits.items():
        if hits:
            print(f"  {CATEGORIES[cat][0]:<11} {len(hits):>5}")
    print(f"Melodic one-shots: {result.melodic_count()}")
    for role, hits in result.melodic.items():
        if hits:
            print(f"  {MELODIC_LABELS[role]:<11} {len(hits):>5}")
    print(f"Loops: {len(result.loops)}"
          + (f" ({sum(1 for h in result.loops if h.bpm)} with a BPM in the name)" if result.loops else ""))
    if verbose:
        for h in [h for hs in result.hits.values() for h in hs] + \
                 [h for hs in result.melodic.values() for h in hs] + result.loops:
            extra = " ".join(x for x in (f"{h.bpm:g} BPM" if h.bpm else "",
                                         f"key {h.key[0]}{'m' if h.key[1] else ''}" if h.key else "") if x)
            print(f"  [{h.kind}:{h.category}] {h.rel}" + (f"  ({extra})" if extra else ""))
    if result.skipped:
        reasons = {}
        for rel, why in result.skipped:
            reasons.setdefault(why.split(" (")[0], []).append(rel)
        print(f"Skipped {len(result.skipped)} files:")
        for why, rels in sorted(reasons.items()):
            print(f"  {why}: {len(rels)}")
            if verbose:
                for r in rels:
                    print(f"      {r}")


def _hit_json(h):
    return {"file": h.rel, "kind": h.kind, "category": h.category, "seconds": round(h.seconds, 3),
            "bpm": h.bpm, "key": f"{h.key[0]}{'m' if h.key[1] else ''}" if h.key else None,
            "guessed": h.guessed}


def _scan_json(result, pack):
    return {
        "pack": str(pack),
        "drums": {c: len(v) for c, v in result.hits.items() if v},
        "melodic": {r: len(v) for r, v in result.melodic.items() if v},
        "loops": len(result.loops),
        "files": [_hit_json(h) for h in [h for hs in result.hits.values() for h in hs]
                  + [h for hs in result.melodic.values() for h in hs] + result.loops],
        "skipped": [{"file": r, "reason": why} for r, why in result.skipped],
        "issues": guide.diagnose(result),
    }


def _kits_json(kits):
    return [{"folder": k.folder, "name": k.name, "kind": k.kind, "pads": len(k.pads),
             "recipes": sorted({p.recipe["role"] for p in k.pads.values()})} for k in kits]


def _report_json(report):
    return {"ok": True, "folder": str(report.folder), "identifier": report.folder.name,
            "kits": [{"folder": f, "name": n, "kind": k, "pads": p} for f, n, k, p in report.kits],
            "counts": report.counts, "oneshots": report.oneshots, "loops": report.loops_copied,
            "cover": report.cover_source, "repeated_categories": sorted(report.reused),
            "drum_light": report.drum_light, "recommendations": report.recommendations,
            "validation": {"errors": report.errors, "warnings": report.warnings,
                           "notes": report.notes}}


def _print_issues(issues):
    if issues:
        print("\nIssues / suggestions:")
        for i in issues:
            print(f"  [{i['severity']}] {i['detail']}\n      -> {i['suggest']}")


def _options(args, title):
    return Options(
        title=title, manufacturer=args.manufacturer, identifier=getattr(args, "identifier", ""),
        version=args.version, description=getattr(args, "description", ""), genre=args.genre,
        max_kits=args.max_kits, max_voices=args.max_voices, max_instruments=args.max_instruments,
        instrument_sources=args.instruments, mode=args.mode, add=tuple(args.add or ()),
        skip=tuple(args.skip or ()), chop=not args.no_chop, drums=args.drums, fx=args.fx == "on",
        oneshots=not args.no_oneshots, previews=not args.no_previews, trim=not args.no_trim,
        cover=getattr(args, "cover", ""), seed=args.seed,
    )


def _library(args):
    lib = library.load(args.library)
    return lib


def cmd_learn(args):
    sources = args.sources or [str(p) for p in library.DEFAULT_SOURCES]
    print("Learning MPCe pad recipes from:\n  " + "\n  ".join(sources))
    lib = library.learn(sources, log=print if args.verbose else (lambda m: None))
    path = library.save(lib, args.library)
    loaded = library.load(path)
    args.result = {"ok": True, "path": str(path), "recipes": len(loaded.recipes),
                   "kits": len(loaded.skeletons),
                   "roles": {r: n for r, (n, _) in loaded.stats().items()},
                   "instrument_layouts": {k: len(loaded.instrument_sets(k)) for k in ("sub", "texture")}}
    print(f"\n{len(loaded.recipes)} pad recipes from {len(loaded.skeletons)} MPCe kits -> {path}")
    for role, (n, w) in loaded.stats().items():
        print(f"  {role:<11} {n:>4}")
    sets = {k: len(loaded.instrument_sets(k)) for k in ("sub", "texture")}
    print(f"Tuned instrument layouts: {sets['sub']} bass, {sets['texture']} pad/texture")
    print("(This library is built from your packs: keep it private, don't share or commit it.)")
    return 0


def cmd_library(args):
    lib = _library(args)
    args.result = {"ok": True, "path": str(lib.path), "recipes": len(lib.recipes),
                   "kits": len(lib.skeletons),
                   "roles": {r: n for r, (n, _) in lib.stats().items()},
                   "sources": sorted({s["source"] for s in lib.skeletons})}
    print(f"{lib.path}: {len(lib.recipes)} recipes, {len(lib.skeletons)} kit skeletons")
    for role, (n, w) in lib.stats().items():
        print(f"  {role:<11} {n:>4} recipes")
        if args.verbose:
            for r in sorted(lib.by_role[role], key=lambda r: -r["weight"]):
                print(f"      {r['voices']} voice(s) x{r['weight']}  {r['source']}")
    return 0


def cmd_scan(args):
    result = _scan(args.pack, args)
    _print_scan(result, args.verbose)
    args.result = dict(ok=True, **_scan_json(result, args.pack))
    _print_issues(args.result["issues"])
    try:
        lib = _library(args)
    except library.LibraryError as e:
        print(f"\n({e})")
        args.result["plan"] = None
        args.result["issues"].append({"id": "no_library", "severity": "error", "detail": str(e),
                                      "suggest": "run: ./mpce-kitmaker learn"})
        return 0
    opts = _options(args, args.title or Path(args.pack).resolve().name)
    kits, reused, _ = plan(result, lib, opts)
    args.result["plan"] = _kits_json(kits)
    args.result["repeated_categories"] = sorted(reused)
    print(f"\nWould build {len(kits)} MPCe kit(s):")
    for k in kits:
        roles = sorted({p.recipe["role"] for p in k.pads.values()})
        print(f"  {k.folder}/{k.name}  ({len(k.pads)} pads; recipes: {', '.join(roles)})")
    if reused:
        print("Some hits repeat across kits (small categories: "
              + ", ".join(CATEGORIES[c][0] for c in sorted(reused)) + ")")
    return 0


def _report(report, args):
    print(f"\nDone: {report.folder}")
    counts = ", ".join(f"{n} {k}" for k, n in report.counts.items())
    print(f"  {len(report.kits)} MPCe kits ({counts}); {report.oneshots} one-shots, "
          f"{report.loops_copied} loops; cover: {report.cover_source}")
    for r in report.recommendations:
        print(f"  RECOMMENDED: {r}")
    for w in report.warnings:
        print(f"  warning: {w}")
    for n in report.notes:
        print(f"  note: {n}")
    if report.reused:
        print("  some hits repeat across kits (small categories: "
              + ", ".join(CATEGORIES[c][0] for c in sorted(report.reused)) + ")")
    if args.xpn:
        report.xpn = str(package_xpn(report.folder))
        print(f"  .xpn for MPC desktop: {report.xpn}")
    if args.install_to:
        report.installed_to = str(install(report.folder, args.install_to))
        print(f"  copied to {report.installed_to}")


INSTALL_HINT = ("\nTo load on your MPC: copy each expansion folder into the 'Expansions' folder at "
                "the root of your SD card / USB drive (or rerun with --install-to /Volumes/<DRIVE>),\n"
                "then open Browser > Expansions. Needs MPC 3.11 or later; MPCe needs a Live III / XL.")


def cmd_build(args):
    audio.require_ffmpeg()
    lib = _library(args)
    result = _scan(args.pack, args)
    _print_scan(result)
    title = args.title or Path(args.pack).resolve().name
    print(f"\nBuilding expansion '{title}' ...")
    _print_issues(guide.diagnose(result))
    report = build(args.pack, result, lib, args.out, _options(args, title), force=args.force)
    args.result = _report_json(report)
    args.result["issues"] = guide.diagnose(result)
    _report(report, args)
    args.result["xpn"] = getattr(report, "xpn", None)
    args.result["installed_to"] = getattr(report, "installed_to", None)
    if not args.install_to:
        print(INSTALL_HINT)
    return 0


def cmd_build_all(args):
    audio.require_ffmpeg()
    lib = _library(args)
    root = Path(args.packs).expanduser()
    if not root.is_dir():
        raise BuildError(f"{root} is not a folder")
    packs = [p for p in sorted(root.iterdir()) if p.is_dir() and not p.name.startswith(".")]
    done, failed, skipped, built = [], [], [], []
    for pack in packs:
        if (pack / "Expansion.xml").exists() or any(pack.glob("*/Expansion.xml")):
            skipped.append((pack.name, "already an MPC expansion"))
            continue
        print(f"\n=== {pack.name} ===")
        try:
            result = _scan(pack, args, quiet=True)
            if not (result.count() or result.melodic_count() or result.loops):
                skipped.append((pack.name, "no usable audio"))
                continue
            print(f"  {result.count()} drums, {result.melodic_count()} melodic, {len(result.loops)} loops")
            report = build(pack, result, lib, args.out, _options(args, pack.name), force=args.force,
                           log=print if args.verbose else (lambda m: None))
            _report(report, args)
            entry = _report_json(report)
            entry.update(pack=str(pack), issues=guide.diagnose(result),
                         xpn=getattr(report, "xpn", None), installed_to=getattr(report, "installed_to", None))
            built.append(entry)
            done.append(report.folder)
        except (BuildError, TemplateError, audio.AudioError) as e:
            print(f"  failed: {e}")
            failed.append((pack.name, str(e).splitlines()[0]))
    args.result = {"ok": not failed, "built": built,
                   "skipped": [{"pack": n, "reason": w} for n, w in skipped],
                   "failed": [{"pack": n, "error": w} for n, w in failed]}
    print(f"\n{len(done)} expansion(s) built in {Path(args.out).expanduser()}")
    for name, why in skipped:
        print(f"  skipped {name}: {why}")
    for name, why in failed:
        print(f"  FAILED {name}: {why}")
    if done and not args.install_to:
        print(INSTALL_HINT)
    return 1 if failed else 0


def cmd_guide(args):
    args.result = guide.as_dict(args.library)
    if not args.json:
        print(guide.as_text(args.library))
    return 0


def _scan_opts(p):
    p.add_argument("--max-seconds", type=float, default=6.0,
                   help="longest drum one-shot (default 6; longer cymbals/FX/vox up to 20)")
    p.add_argument("--strict-names", action="store_true",
                   help="skip files whose names don't say what they are (default: treat as perc)")


def _kit_opts(p):
    p.add_argument("--library", default=str(library.DEFAULT_LIBRARY),
                   help=f"pad recipe library (default {library.DEFAULT_LIBRARY})")
    p.add_argument("-m", "--manufacturer", default="MPCe Kitmaker", help="shown next to the title")
    p.add_argument("--version", dest="version", default="1.0.0", help="expansion version")
    p.add_argument("--genre", default=None,
                   help="genre prefix for kit names, e.g. Trap (default: guessed from the title)")
    p.add_argument("--seed", default=None,
                   help="random seed for recipe choices (default: from the title, so rebuilds match)")
    p.add_argument("--max-kits", type=int, default=24, help="most kits of each type (default 24)")
    p.add_argument("--max-voices", type=int, default=8, help="most sounds on one drum pad (default 8)")
    p.add_argument("--max-instruments", type=int, default=12,
                   help="most tuned instrument kits per pack (default 12)")
    p.add_argument("--instruments", choices=["auto", "all", "none"], default="auto",
                   help="which melodic sounds get a tuned 16-pad instrument kit: auto = bass/808 and "
                        "pads/textures, all = every melodic one-shot (default auto)")
    p.add_argument("--mode", choices=list(MODES), default="full",
                   help="full = presets + groups (default); presets = 16-pad MPCe kits blending "
                        "drums, one-shots and loops, plus tuned instruments; groups = one kit per "
                        "sound type holding every sound of it (all drums, all loops, ...)")
    p.add_argument("--drums", choices=["auto", "full", "light"], default="auto",
                   help="auto (default): packs with too few drum one-shots get melodic & "
                        "percussion presets plus one Drums & Perc kit; full = drums on every "
                        "preset; light = always the melodic & percussion layout")
    p.add_argument("--no-chop", action="store_true",
                   help="don't cut extra drum hits out of the pack's drum loops")
    p.add_argument("--add", action="append", choices=list(EXTRA_TYPES),
                   help="also build single-type 16-pad kits: drum, melodic or loop (repeatable)")
    p.add_argument("--skip", action="append", choices=KIT_TYPES,
                   help="don't build this kit type (repeatable)")
    p.add_argument("--fx", choices=["off", "on"], default="on",
                   help="program insert effects from the learned kits active (on) or bypassed")
    p.add_argument("--no-oneshots", action="store_true", help="don't include loose one-shots/loops")
    p.add_argument("--no-previews", action="store_true", help="don't render kit audition previews")
    p.add_argument("--no-trim", action="store_true", help="keep leading/trailing silence on drum hits")
    p.add_argument("--xpn", action="store_true", help="also package a .xpn (MPC desktop install)")
    p.add_argument("--install-to", help="drive to copy into, e.g. /Volumes/MPC (writes /Expansions/<id>)")
    p.add_argument("-o", "--out", default=str(DEFAULT_OUT),
                   help=f"where to write expansion folders (default {DEFAULT_OUT})")
    p.add_argument("-f", "--force", action="store_true", help="replace existing builds")
    p.add_argument("-v", "--verbose", action="store_true")
    _json_opt(p)


def _json_opt(p):
    p.add_argument("--json", action="store_true",
                   help="print one JSON result object on stdout (progress goes to stderr)")


def build_parser():
    ap = argparse.ArgumentParser(prog="mpce-kitmaker", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-V", action="version", version=f"%(prog)s {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    g = sub.add_parser("guide", help="the recommended workflow + checks of this machine "
                                     "(start here; AI agents: use --json)")
    g.add_argument("--library", default=str(library.DEFAULT_LIBRARY))
    g.add_argument("--json", action="store_true", help="machine-readable steps, rules and status")
    g.set_defaults(func=cmd_guide)

    le = sub.add_parser("learn", help="build the pad-recipe library from MPCe kits you own")
    le.add_argument("sources", nargs="*",
                    help="folders/.xtd files to learn from (default ~/Music/MPC/packs and templates)")
    le.add_argument("--library", default=str(library.DEFAULT_LIBRARY))
    le.add_argument("-v", "--verbose", action="store_true")
    _json_opt(le)
    le.set_defaults(func=cmd_learn)

    li = sub.add_parser("library", help="show what's in the recipe library")
    li.add_argument("--library", default=str(library.DEFAULT_LIBRARY))
    li.add_argument("-v", "--verbose", action="store_true")
    _json_opt(li)
    li.set_defaults(func=cmd_library)

    b = sub.add_parser("build", help="build one MPCe expansion from a sample pack")
    b.add_argument("pack", help="sample pack folder (searched recursively)")
    b.add_argument("-t", "--title", help="expansion title (default: pack folder name)")
    b.add_argument("--identifier", default="",
                   help="reverse-DNS id, e.g. personal.yourname.packname (default derived)")
    b.add_argument("--description", default="")
    b.add_argument("--cover", default="", help="cover image (default: pack artwork, else generated)")
    _scan_opts(b)
    _kit_opts(b)
    b.set_defaults(func=cmd_build)

    ba = sub.add_parser("build-all", help="build one expansion per pack folder inside a folder")
    ba.add_argument("packs", help="folder whose sub-folders are sample packs")
    _scan_opts(ba)
    _kit_opts(ba)
    ba.set_defaults(func=cmd_build_all)

    s = sub.add_parser("scan", help="show how a pack would be sorted into kits (writes nothing)")
    s.add_argument("pack")
    s.add_argument("-t", "--title")
    _scan_opts(s)
    _kit_opts(s)
    s.set_defaults(func=cmd_scan)
    return ap


def main(argv=None):
    args = build_parser().parse_args(argv)
    want_json = getattr(args, "json", False)
    args.result = None
    out = sys.stdout
    try:
        # with --json, everything human-readable goes to stderr; stdout gets one JSON object
        with contextlib.redirect_stdout(sys.stderr) if want_json else contextlib.nullcontext():
            code = args.func(args)
    except (BuildError, TemplateError, audio.AudioError, library.LibraryError) as e:
        if want_json:
            out.write(json.dumps({"ok": False, "error": str(e)}, indent=2) + "\n")
        print(f"error: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    if want_json:
        out.write(json.dumps(args.result if args.result is not None else {"ok": code == 0},
                             indent=2, default=str) + "\n")
    return code


if __name__ == "__main__":
    sys.exit(main())
