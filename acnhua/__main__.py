"""CLI: python -E -m acnhua <init|translate|build|status> (run from the repo root)."""
import argparse
import sys

from .build_mod import build
from .config import load_config
from .corpus import iter_corpus
from .db import Selector, StateDB


def _selector(cfg, args, allow_all=False) -> Selector:
    if getattr(args, "pilot", False):
        return Selector(list(cfg.pilot.archives), list(cfg.pilot.file_prefixes))
    if getattr(args, "archives", None):
        return Selector([a for a in args.archives.split(",") if a], [])
    if getattr(args, "prefix", None):
        return Selector([], [args.prefix])
    if allow_all:
        db = StateDB(cfg.paths.db)
        try:
            names = [r[0] for r in db._con.execute("SELECT DISTINCT archive FROM lines")]
        finally:
            db.close()
        return Selector(names, [])
    raise SystemExit("choose one of --pilot, --archives A,B, --prefix P")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="acnhua", description="ACNH EN->UK translation pipeline")
    ap.add_argument("--config", default="config.toml")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init", help="create the DB and load the USen/EUru corpus")
    t = sub.add_parser("translate", help="translate pending lines via Ollama")
    g = t.add_mutually_exclusive_group(required=True)
    g.add_argument("--pilot", action="store_true")
    g.add_argument("--archives")
    g.add_argument("--prefix")
    t.add_argument("--max-minutes", type=float, default=None)
    sub.add_parser("build", help="write the mod archives")
    s = sub.add_parser("status", help="counts per status")
    s.add_argument("--pilot", action="store_true")
    args = ap.parse_args(argv)
    cfg = load_config(args.config)

    if args.cmd == "init":
        db = StateDB(cfg.paths.db)
        try:
            n = db.upsert_entries(iter_corpus(cfg.paths.romfs_message))
        finally:
            db.close()
        print(f"init: {n} new lines added")
    elif args.cmd == "translate":
        from .translate import run
        print(run(cfg, _selector(cfg, args), args.max_minutes))
    elif args.cmd == "build":
        counts = build(cfg)
        for a, n in counts.items():
            print(f"{a}: {n} lines replaced")
        print(f"total: {sum(counts.values())} lines in {len(counts)} archives -> "
              f"{cfg.paths.mod_out}")
    elif args.cmd == "status":
        sel = _selector(cfg, args, allow_all=True)
        db = StateDB(cfg.paths.db)
        try:
            counts = db.counts(sel)
        finally:
            db.close()
        for st, n in counts.items():
            print(f"{st}: {n}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
