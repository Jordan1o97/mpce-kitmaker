"""mpce-kitmaker: turn a drum sample pack into an MPC expansion of MPCe kits."""

import argparse
import sys
from pathlib import Path

from . import __version__, audio
from .build import BuildError, Options, build, install, package_xpn, plan_kits, PAD_LAYOUT
from .scan import CATEGORIES, scan
from .template import Template, TemplateError, find_template

DEFAULT_OUT = Path.home() / "Music" / "MPC" / "Expansions"


def _scan(args):
    if not Path(args.pack).is_dir():
        raise BuildError(f"{args.pack} is not a folder")
    print(f"Scanning {args.pack} ...")
    return scan(args.pack, max_seconds=args.max_seconds, include_unknown=not args.strict_names)


def _print_scan(result, verbose=False):
    print(f"\nFound {result.count()} drum one-shots:")
    for cat, hits in result.hits.items():
        if hits:
            print(f"  {CATEGORIES[cat][0]:<11} {len(hits):>5}")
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


def cmd_scan(args):
    result = _scan(args)
    _print_scan(result, args.verbose)
    if args.verbose:
        for cat, hits in result.hits.items():
            for h in hits:
                print(f"  [{CATEGORIES[cat][0]}] {h.rel}")
    if result.count():
        kits, reused, unused = plan_kits(result, args.hits_per_pad, args.max_kits)
        print(f"\nWould build {len(kits)} MPCe kit(s), {args.hits_per_pad} hits per pad max.")
        for pad, (cat, fb) in enumerate(PAD_LAYOUT):
            print(f"  pad A{pad + 1:02d}: {CATEGORIES[cat][0]}"
                  + (f" (else {', '.join(CATEGORIES[c][0] for c in fb)})" if fb else ""))
        if reused:
            print("Some hits repeat across kits (not enough of: "
                  + ", ".join(CATEGORIES[c][0] for c in sorted(reused)) + ")")
        if unused:
            print("Not placed on any pad (raise --max-kits to use them): "
                  + ", ".join(f"{CATEGORIES[c][0]} {n}" for c, n in unused.items()))
    return 0


def cmd_template(args):
    t = Template(find_template(args.template), args.archetype_pad)
    print(f"Template: {t.path}")
    print(f"Track: {t.track_name!r}  header: {t.header.decode().splitlines()[:3]}")
    print("pad  xfade  zone  layers  mute  mono  samples")
    for i, names, xf, zpt, nl, mg, mono in t.describe():
        mark = "  <- MPCe pad copied for every new pad" if i == t.archetype_index else ""
        print(f"{i:>3}  {xf:>5}  {zpt:>4}  {nl:>6}  {mg:>4}  {str(mono):>5}  {', '.join(names)}{mark}")
    return 0


def cmd_build(args):
    audio.require_ffmpeg()
    template = Template(find_template(args.template), args.archetype_pad)
    print(f"Template: {template.path.name} (pad {template.archetype_index} is the MPCe pad model)")
    result = _scan(args)
    _print_scan(result)
    title = args.title or Path(args.pack).resolve().name
    opts = Options(
        title=title, manufacturer=args.manufacturer, identifier=args.identifier,
        version=args.version, description=args.description, hits_per_pad=args.hits_per_pad,
        max_kits=args.max_kits, fx=args.fx == "on", oneshots=not args.no_oneshots,
        previews=not args.no_previews, trim=not args.no_trim, cover=args.cover,
    )
    print(f"\nBuilding expansion '{title}' ...")
    report = build(args.pack, result, template, args.out, opts, force=args.force)

    print(f"\nDone: {report.folder}")
    print(f"  {len(report.kits)} MPCe kits, {report.oneshots} one-shots, cover: {report.cover_source}")
    for w in report.warnings:
        print(f"  warning: {w}")
    for n in report.notes:
        print(f"  note: {n}")
    if report.reused:
        print("  some hits repeat across kits (small categories: "
              + ", ".join(CATEGORIES[c][0] for c in sorted(report.reused)) + ")")
    if report.unused:
        print("  hits not placed on pads (raise --max-kits): "
              + ", ".join(f"{CATEGORIES[c][0]} {n}" for c, n in report.unused.items()))
    if args.xpn:
        print(f"  .xpn for MPC desktop: {package_xpn(report.folder)}")
    if args.install_to:
        print(f"  copied to {install(report.folder, args.install_to)}")
    else:
        print("\nTo load it on your MPC: copy the folder above into the 'Expansions' folder at the "
              "root of your SD card / USB drive (or rerun with --install-to /Volumes/<DRIVE>),\n"
              "then open Browser > Expansions. Needs MPC 3.11 or later.")
    return 0


def _common(p):
    p.add_argument("pack", help="sample pack folder (searched recursively)")
    p.add_argument("--hits-per-pad", type=int, default=8,
                   help="hits sliced onto each pad (8 = one per MPCe layer; 16 = 2-step round "
                        "robin per position). Default 8")
    p.add_argument("--max-kits", type=int, default=24, help="most kits to build (default 24)")
    p.add_argument("--max-seconds", type=float, default=6.0,
                   help="longer files are treated as loops and skipped (default 6)")
    p.add_argument("--strict-names", action="store_true",
                   help="skip files whose names don't say what they are (default: treat as perc)")


def build_parser():
    ap = argparse.ArgumentParser(prog="mpce-kitmaker", description=__doc__)
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("build", help="build an MPCe expansion from a sample pack")
    _common(b)
    b.add_argument("-o", "--out", default=str(DEFAULT_OUT),
                   help=f"where to write the expansion folder (default {DEFAULT_OUT})")
    b.add_argument("-t", "--title", help="expansion title (default: pack folder name)")
    b.add_argument("-m", "--manufacturer", default="MPCe Kitmaker", help="shown next to the title")
    b.add_argument("--identifier", default="",
                   help="reverse-DNS id, e.g. personal.yourname.packname (default derived)")
    b.add_argument("--version", dest="version", default="1.0.0", help="expansion version")
    b.add_argument("--description", default="")
    b.add_argument("--template", help="MPCe drum track (.xtd) to copy pad settings from "
                                      "(default: first .xtd in ~/Music/MPC/templates or $MPCE_TEMPLATE)")
    b.add_argument("--archetype-pad", type=int, help="template pad index to use as the MPCe pad model")
    b.add_argument("--fx", choices=["off", "on"], default="off",
                   help="leave the template's insert effects bypassed (off) or active (on)")
    b.add_argument("--cover", default="", help="cover image (default: pack artwork, else generated)")
    b.add_argument("--no-oneshots", action="store_true", help="don't include the loose one-shots")
    b.add_argument("--no-previews", action="store_true", help="don't render kit audition previews")
    b.add_argument("--no-trim", action="store_true", help="keep leading/trailing silence on hits")
    b.add_argument("--xpn", action="store_true", help="also package a .xpn (MPC desktop install)")
    b.add_argument("--install-to", help="drive to copy into, e.g. /Volumes/MPC (writes /Expansions/<id>)")
    b.add_argument("-f", "--force", action="store_true", help="replace an existing build")
    b.set_defaults(func=cmd_build)

    s = sub.add_parser("scan", help="show how a pack would be sorted into kits (writes nothing)")
    _common(s)
    s.add_argument("-v", "--verbose", action="store_true", help="list every file")
    s.set_defaults(func=cmd_scan)

    t = sub.add_parser("template", help="show the MPCe template's pads")
    t.add_argument("template", nargs="?", help="template .xtd (default: auto)")
    t.add_argument("--archetype-pad", type=int)
    t.set_defaults(func=cmd_template)
    return ap


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (BuildError, TemplateError, audio.AudioError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
