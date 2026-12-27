"""CLI: python -E -m acnhua <init|translate|build|pack|status|requeue|dashboard|names|series|critters|fit|review>
(run from the repo root)."""
import argparse
import os
import sys
from pathlib import Path

from .build_mod import build
from .checks import build_charset
from .config import load_config
from .corpus import iter_corpus, iter_swkbd
from .db import Selector, StateDB


def _selector(cfg, args, allow_all=False) -> Selector:
    if getattr(args, "pilot", False):
        return Selector(list(cfg.pilot.archives), list(cfg.pilot.file_prefixes))
    if getattr(args, "archives", None):
        return Selector([a for a in args.archives.split(",") if a], [])
    if getattr(args, "prefix", None):
        return Selector([], [args.prefix])
    if allow_all or getattr(args, "all", False):
        db = StateDB(cfg.paths.db)
        try:
            names = [r[0] for r in db._con.execute("SELECT DISTINCT archive FROM lines")]
        finally:
            db.close()
        return Selector(names, [])
    raise SystemExit("choose one of --all, --pilot, --archives A,B, --prefix P")


def safe_console(*streams):
    """A character the console code page (cp1251) cannot show must not kill a long run."""
    for s in streams or (sys.stdout, sys.stderr):
        reconfigure = getattr(s, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(errors="backslashreplace")


def _add_selector(p, required=True):
    g = p.add_mutually_exclusive_group(required=required)
    g.add_argument("--all", action="store_true", help="every archive, [bulk] order first")
    g.add_argument("--pilot", action="store_true")
    g.add_argument("--archives")
    g.add_argument("--prefix")


def _open_running_page(url, no_browser) -> None:
    print(f"names: сторінка глосарію вже відкрита: {url}", flush=True)
    if not no_browser:
        import webbrowser
        webbrowser.open(url)


def _serve_names(cfg, names_path, port, no_browser, check=False) -> int:
    from .names_server import make_server, page_running
    url = f"http://127.0.0.1:{port}/"
    if check:   # for the launcher: 0 (and the page opened) when it is already running
        if page_running(port):
            _open_running_page(url, no_browser)
            return 0
        return 1
    if not os.path.exists(names_path):
        raise SystemExit(f"{names_path} not found: run `python -E -m acnhua names init` first")
    from .names_propose import drop_echo_puns
    try:
        if n := drop_echo_puns(names_path):
            print(f"names: {n} puns that only repeat the name dropped", flush=True)
    except OSError:   # names.tsv open in Excel: the page still starts
        pass
    try:
        server = make_server(names_path, cfg, port=port)
    except OSError:
        if page_running(port):
            _open_running_page(url, no_browser)
            return 0
        print(f"names: порт {port} зайнятий іншою програмою; запусти з іншим --port", flush=True)
        return 1
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    print(f"names: review page at {url} (Ctrl+C stops it)", flush=True)
    if not no_browser:
        import webbrowser
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("names: stopped")
    finally:
        server.server_close()
    return 0


def main(argv=None) -> int:
    safe_console()
    ap = argparse.ArgumentParser(prog="acnhua", description="ACNH EN->UK translation pipeline")
    ap.add_argument("--config", default="config.toml")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init", help="create the DB and load the USen/EUru corpus")
    t = sub.add_parser("translate", help="translate pending lines via Ollama")
    _add_selector(t)
    t.add_argument("--max-minutes", type=float, default=None)
    sub.add_parser("build", help="write the mod archives")
    sub.add_parser("pack", help="zip the built mod for a release, write the console branch's tree")
    sub.add_parser("dashboard", help="rewrite state/dashboard.html and print its path")
    s = sub.add_parser("status", help="counts per status")
    s.add_argument("--pilot", action="store_true")
    q = sub.add_parser("requeue", help="set failed (or all done) lines back to pending")
    w = q.add_mutually_exclusive_group(required=True)
    w.add_argument("--failed", action="store_true", help="lines with status failed")
    w.add_argument("--all-done", action="store_true",
                   help="lines with status done (re-translate them with the current checks)")
    _add_selector(q)
    nm = sub.add_parser("names", help="character-name glossary (names.tsv)")
    nm.add_argument("action", choices=["init", "apply", "propose", "serve"])
    nm.add_argument("--max-minutes", type=float, default=None,
                    help="propose: stop after this many minutes")
    nm.add_argument("--port", type=int, default=8765, help="serve: port on 127.0.0.1")
    nm.add_argument("--no-browser", action="store_true", help="serve: do not open the page")
    nm.add_argument("--check", action="store_true",
                    help="serve: only open an already running page; exit 1 when there is none")
    sr = sub.add_parser("series", help="series glossary of item names (series.tsv)")
    sr.add_argument("action", choices=["init", "propose"])
    rv = sub.add_parser("review", help="the reviewer model (EN + UK only)")
    rv.add_argument("action", choices=["exam", "export", "import", "owner", "apply",
                                       "text-export", "text-import"],
                    help="exam: score reviewer models on the owner's corrections; export: "
                         "item names due for review; import: the reviewer's verdicts")
    rv.add_argument("--round", type=int, default=1, help="export/import: review round")
    rv.add_argument("--file", default=None, help="export/import: the exported names (TSV)")
    rv.add_argument("--verdicts", default=None, help="import: the reviewer's verdicts (TSV)")
    rv.add_argument("--models", default="mamaylm,gemma4,lapa",
                    help="comma-separated Ollama models to examine")
    rt = sub.add_parser("retry", help="send finished lines back to the queue (translation kept)")
    rt.add_argument("action", choices=["tags", "broken", "stand-ins", "failed"],
                    help="tags: lines whose tags were placed by position; broken: inserted words "
                         "glued into a word, empty colour spans (spaces fixed in place); "
                         "failed: failed lines")
    ft = sub.add_parser("fit", help="line widths in the game font (state/fit.json)")
    ft.add_argument("action", choices=["init", "apply", "check"],
                    help="init: measure the font and the windows; apply: re-wrap done lines; "
                         "check: only count what would change")
    ft.add_argument("--since", help="only lines updated at or after this time (YYYY-MM-DD…)")
    cr = sub.add_parser("critters", help="real names of insects, fish, sea creatures (critters.tsv)")
    cr.add_argument("action", choices=["init", "propose"],
                    help="init: look the names up (Wikidata, ref/stardew; needs internet)")
    args = ap.parse_args(argv)
    cfg = load_config(args.config)

    if args.cmd == "init":
        db = StateDB(cfg.paths.db)
        try:
            n = db.upsert_entries(iter_corpus(cfg.paths.romfs_message))
            n += db.upsert_entries(iter_swkbd(Path(cfg.paths.romfs_message).parent))
        finally:
            db.close()
        print(f"init: {n} new lines added")
        cs = build_charset(cfg.paths.db)
        print(f"init: output character whitelist of {len(cs)} characters cached")
    elif args.cmd == "translate":
        from .translate import run
        print(run(cfg, _selector(cfg, args), args.max_minutes, priority=cfg.bulk_order))
    elif args.cmd == "pack":
        from .package import pack
        # mod_out is <mod>/atmosphere/contents/<title id>/romfs/Message
        print(pack(Path(cfg.paths.mod_out).parents[4], cfg.version))
    elif args.cmd == "build":
        counts = build(cfg)
        for a, n in counts.items():
            print(f"{a}: {n} lines replaced")
        print(f"total: {sum(counts.values())} lines in {len(counts)} archives -> "
              f"{cfg.paths.mod_out}")
    elif args.cmd == "dashboard":
        from .dashboard import write_dashboard
        StateDB(cfg.paths.db).close()   # creates the runs table on an older DB
        print(write_dashboard(cfg.paths.db).resolve())
    elif args.cmd == "status":
        sel = _selector(cfg, args, allow_all=True)
        db = StateDB(cfg.paths.db)
        try:
            counts = db.counts(sel)
        finally:
            db.close()
        for st, n in counts.items():
            print(f"{st}: {n}")
    elif args.cmd == "requeue":
        status = "failed" if args.failed else "done"
        db = StateDB(cfg.paths.db)
        try:
            n = db.requeue(_selector(cfg, args), status)
        finally:
            db.close()
        print(f"requeue: {n} {status} lines set back to pending")
    elif args.cmd == "names":
        from .names import NAMES_FILE, apply_names, init_names, load_names
        if args.action == "init":
            added, seeded = init_names(cfg.paths.db, NAMES_FILE, cfg.paths.glossary)
            print(f"names: {added} added, {seeded} taken from {cfg.paths.glossary.name} "
                  f"-> {NAMES_FILE}")
        elif args.action == "propose":
            from .names_propose import propose_all
            res = propose_all(cfg, NAMES_FILE, max_minutes=args.max_minutes)
            print(f"names: {res['puns']} puns proposed, {res['forms']} case-form sets checked, "
                  f"{res['left']} entries left")
        elif args.action == "serve":
            return _serve_names(cfg, NAMES_FILE, args.port, args.no_browser, args.check)
        else:
            done, failed = apply_names(cfg.paths.db, load_names(NAMES_FILE))
            print(f"names: {done} name strings written, {failed} failed")
    elif args.cmd == "series":
        from .names import NAMES_FILE, load_names
        from .series import SERIES_FILE, init_series, propose_series
        if args.action == "init":
            names = {e.en.lower() for e in load_names(NAMES_FILE)}
            print(f"series: {init_series(cfg.paths.db, SERIES_FILE, names)} added -> "
                  f"{SERIES_FILE}")
        else:
            print(f"series: {propose_series(cfg, SERIES_FILE)} entries still without a rendering")
    elif args.cmd == "retry":
        from .retry import requeue_broken, requeue_failed, requeue_tags
        if args.action == "broken":
            fixed, n = requeue_broken(cfg.paths.db)
            print(f"retry: {fixed} colour spans fixed in place")
        elif args.action == "stand-ins":
            from .retry import requeue_stand_ins
            n = requeue_stand_ins(cfg.paths.db)
        else:
            n = (requeue_tags if args.action == "tags" else requeue_failed)(cfg.paths.db)
        print(f"retry: {n} lines back in the queue")
    elif args.cmd == "review" and args.action == "owner":
        from .review import init_owner
        print(f"review: {init_owner(cfg.paths.db)} names added to review_owner.tsv")
    elif args.cmd == "review" and args.action == "apply":
        from .review import apply_owner
        r = apply_owner(cfg)
        print(f"review: {r['written']} names written, {r['kept']} kept as they were, "
              f"{len(r['failed'])} failed")
        for f in r["failed"]:
            print(f"  {f}")
    elif args.cmd == "review" and args.action in ("text-export", "text-import"):
        from .review import export_text, import_text_verdicts
        lines = args.file or f"state/review_text_r{args.round}.tsv"
        if args.action == "text-export":
            n = export_text(cfg.paths.db, lines, args.round)
            print(f"review: {n} lines for round {args.round} -> {lines}")
        else:
            r = import_text_verdicts(cfg.paths.db, lines, args.verdicts, args.round)
            print(f"review: {r['ok']} ok, {r['requeued']} back to the model, "
                  f"{r['to_owner']} to the owner, {r['missing']} without a verdict")
    elif args.cmd == "review" and args.action in ("export", "import"):
        from .review import export_names, import_verdicts
        names = args.file or f"state/review_names_r{args.round}.tsv"
        if args.action == "export":
            n = export_names(cfg.paths.db, names, args.round)
            print(f"review: {n} names for round {args.round} -> {names}")
        else:
            r = import_verdicts(cfg.paths.db, names, args.verdicts, args.round)
            print(f"review: {r['ok']} ok, {r['requeued']} back to the model, "
                  f"{r['to_owner']} to the owner, {r['missing']} without a verdict")
    elif args.cmd == "review":
        from .llm import chat
        from .names_propose import one_line_chat
        from .review import run_exam

        def ask(*a):
            # one line keeps a talkative model short; a model that opens with a line break
            # (gemma4) then says nothing, so it is asked again without the stop
            return one_line_chat(*a).strip() or chat(*a)
        res = run_exam(ask, cfg.ollama.url, args.models.split(","), cfg.ollama.timeout,
                       progress=lambda m: print(m, flush=True),
                       cache_path=Path(cfg.paths.db).parent / "review_exam.json")
        for name, r in res.items():
            print(f"{name:28} caught {r['caught']:3}/{r['bad']} ({r['recall']:.0%})  "
                  f"false alarms {r['false_alarms']:3}/{r['good']} ({r['false_alarm_rate']:.0%})"
                  + (f"  unparsed {r['unparsed']}" if "unparsed" in r else ""), flush=True)
    elif args.cmd == "fit":
        from .fit import FIT_FILE, apply_fit, build_fit, load_fit
        if args.action == "init":
            fit = build_fit(Path(cfg.paths.romfs_message).parent, cfg.paths.db)
            print(f"fit: {len(fit.widths)} glyphs, windows {fit.caps} -> {FIT_FILE}")
        else:
            fit = load_fit()
            if fit is None:
                print(f"fit: {FIT_FILE} missing; run: python -E -m acnhua fit init")
                return 1
            r = apply_fit(cfg.paths.db, fit, dry_run=args.action == "check", since=args.since)
            print(f"fit: {r['done']} done lines, {r['rewrapped']} re-wrapped, "
                  f"{r['too_long']} still too long" + (" (check only)" if args.action == "check" else ""))
    elif args.cmd == "critters":
        from .critters import CRITTERS_FILE, init_critters, propose_critters
        if args.action == "init":
            print(f"critters: {init_critters(cfg.paths.db, CRITTERS_FILE)} added -> {CRITTERS_FILE}")
        else:
            print(f"critters: {propose_critters(cfg, CRITTERS_FILE)} still without a name")
    return 0


if __name__ == "__main__":
    sys.exit(main())
