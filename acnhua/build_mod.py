"""Builds the LayeredFS mod: RU archives with `done` translations and manual overrides substituted."""
from collections import Counter
from pathlib import Path

from .db import StateDB
from .formats.msbt import load_archive, markup_to_raw, raw_to_markup, save_archive
from .formats.rstb import load_rstb, save_rstb
from .tags import Tag, decode_variants, split_markup


def load_overrides(path) -> dict:
    """{(archive, file, label): markup} from `archive/file<TAB>label<TAB>markup` lines.

    A literal backslash-n in the markup column stands for a newline. Blank and `#` lines are
    skipped; a missing file means no overrides.
    """
    path = Path(path)
    out = {}
    if not path.is_file():
        return out
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip() or line.startswith("#"):
            continue
        cols = line.split("\t")
        if len(cols) != 3 or "/" not in cols[0]:
            print(f"warning: overrides line {n} malformed, ignored")
            continue
        archive, file = cols[0].split("/", 1)
        out[(archive, file, cols[1])] = cols[2].replace("\\n", "\n")
    return out


def _tag_key(tag: Tag):
    v = decode_variants(tag)
    if v is not None:
        return ("variant", tag.group, tag.type, v[0], len(v[1]))
    return ("tag", tag.group, tag.type, tag.params, tag.closing)


def _tag_multiset(markup: str) -> Counter:
    return Counter(_tag_key(p) for p in split_markup(markup) if isinstance(p, Tag))


def override_valid(ru_markup: str, markup: str) -> bool:
    return _tag_multiset(markup) == _tag_multiset(ru_markup)


CASE_TABLE = (50, 22)     # one per declined word: the Ukrainian name has its own count
GENDER = (50, 0)          # the gender of the name: the Ukrainian one may differ
SYLLABLE = (100, 12)      # song syllables: the Ukrainian lyric has its own count


def _loose_key(tag: Tag):
    if (tag.group, tag.type) == GENDER:
        return ("gender",)
    return _tag_key(tag)


def _loose_multiset(markup: str) -> Counter:
    return Counter(_loose_key(p) for p in split_markup(markup)
                   if isinstance(p, Tag) and (p.group, p.type) not in (CASE_TABLE, SYLLABLE))


def _has(markup: str, kind) -> bool:
    return any(isinstance(p, Tag) and (p.group, p.type) == kind for p in split_markup(markup))


PAGE_BREAK_TAG = "{0.4}"
PAGE_CHARS = 40          # a full page is about 90
PLAYER_GENDER = ("variant", 50, 6, "", 2)    # masculine|feminine by the player's gender


def translation_valid(ru_markup: str, markup: str, en: str = "") -> bool:
    """A done translation may differ from RU where the pipeline means it to: its own number of
    case tables (none for an indeclinable name) and song syllables, its own name gender, and
    EN insertions RU dropped
    (checks.en_extras), EN page breaks where RU has fewer pages, more player-gender variants
    (Ukrainian verbs show the player's gender where RU found a neutral wording). Every other tag
    must be there exactly as in RU."""
    from .checks import en_extras, visible_text
    if override_valid(ru_markup, markup):
        return True
    # no case table is fine (an indeclinable name: барбекю), no syllables is not (a song)
    if _has(ru_markup, SYLLABLE) and not _has(markup, SYLLABLE):
        return False
    uk, ru = _loose_multiset(markup), _loose_multiset(ru_markup)
    if ru - uk:
        return False
    allowed = Counter(_loose_key(t) for t in en_extras(en, ru_markup)) if en else Counter()
    # where RU has fewer pages than EN (RU wrote another text), the EN page breaks may be used
    # and a long text may have a page for every PAGE_CHARS letters (wrap.split_pages: the game
    # would turn the page after 3 lines anyway)
    pages = max(en.count(PAGE_BREAK_TAG), len(visible_text(markup)) // PAGE_CHARS)
    if en and pages > ru_markup.count(PAGE_BREAK_TAG):
        (pb,) = [t for t in split_markup(PAGE_BREAK_TAG) if isinstance(t, Tag)]
        allowed[_loose_key(pb)] += pages - ru_markup.count(PAGE_BREAK_TAG)
    extra = (uk - ru) - allowed
    extra.pop(PLAYER_GENDER, None)
    return not extra


# The game capitalises the first letter of a name in lists and headers (catalogue, inventory)
# with a table that only knows the Russian letters: і/ї stay small. Their Latin look-alikes
# (same glyphs, same widths in the font) are capitalised.
LATIN_LOOKALIKE = {"і": "i", "ї": "ï"}


def capitalisable(markup: str) -> str:
    """The String markup with a leading і/ї (after any tags) swapped for its Latin look-alike."""
    parts = split_markup(markup)
    for k, part in enumerate(parts):
        if isinstance(part, Tag):
            continue
        if part and part[0] in LATIN_LOOKALIKE:
            parts[k] = LATIN_LOOKALIKE[part[0]] + part[1:]
            return "".join(str(x) for x in parts)
        if part:
            return markup
    return markup


def build(cfg) -> dict:
    """Write every *_EUru.sarc.zs into cfg.paths.mod_out. Returns {archive: replaced lines}."""
    src = Path(cfg.paths.romfs_message)
    out_dir = Path(cfg.paths.mod_out)
    out_dir.mkdir(parents=True, exist_ok=True)
    overrides = load_overrides(cfg.paths.overrides)
    paths = {p.name[: -len("_EUru.sarc.zs")]: p for p in sorted(src.glob("*_EUru.sarc.zs"))}
    for key in sorted(k for k in overrides if k[0] not in paths):
        print(f"warning: override {key[0]}/{key[1]}:{key[2]}: unknown archive, ignored")
    db = StateDB(cfg.paths.db)
    counts = {}
    sizes = {}
    try:
        for archive, path in paths.items():
            arc = load_archive(path)
            index = {(f, l): (f, i) for f, m in arc.items() for i, l in enumerate(m.labels)}
            chosen = {}
            ens = {(f, l): en for f, l, en in db._con.execute(
                "SELECT file, label, en FROM lines WHERE archive=? AND status='done'", (archive,))}
            for (f, l), markup in db.done_lines(archive).items():
                if (f, l) not in index:
                    continue
                fi, i = index[(f, l)]
                # same tag check as overrides: a translation saved under older/looser checks
                # must not reach the mod with broken tags
                if not translation_valid(raw_to_markup(arc[fi].messages[i]), markup or "",
                                         ens.get((f, l), "")):
                    print(f"warning: {archive}/{f}:{l}: done translation's tags differ from the "
                          f"RU line, RU kept")
                    continue
                chosen[(f, l)] = capitalisable(markup) if archive == "String" else markup
            for (a, f, l), markup in overrides.items():
                if a != archive:
                    continue
                if (f, l) not in index:
                    print(f"warning: override {archive}/{f}:{l}: label not in archive, ignored")
                    continue
                fi, i = index[(f, l)]
                if not override_valid(raw_to_markup(arc[fi].messages[i]), markup):
                    print(f"warning: override {archive}/{f}:{l}: tags differ from the RU line, "
                          f"ignored")
                    continue
                chosen[(f, l)] = markup
            replaced, n = {}, 0
            for (f, l), markup in chosen.items():
                if (f, l) not in index:
                    continue
                fi, i = index[(f, l)]
                try:
                    raw = markup_to_raw(markup)
                except (ValueError, UnicodeEncodeError) as e:
                    print(f"warning: {archive}/{f}:{l}: invalid markup, RU kept ({e})")
                    continue
                arc[fi].messages[i] = raw
                replaced[fi] = arc[fi]
                n += 1
            sizes[path.name[:-3]] = save_archive(out_dir / path.name, path, replaced)
            counts[archive] = n
    finally:
        db.close()
    counts.update(build_swkbd(cfg, src.parent, out_dir.parent))
    sizes.update(copy_assets(Path(cfg.paths.assets), src.parent, out_dir.parent))
    write_size_table(src.parent, out_dir.parent, sizes)
    return counts


def build_swkbd(cfg, romfs_root: Path, mod_root: Path) -> dict:
    """The game's own keyboard messages (Swkbd/message/EUru/*.msbt.szs, Yaz0 MSBT). They have no
    size-table entry. Returns {"Swkbd": replaced lines}, or {} without the romfs files."""
    from .corpus import SWKBD_ARCHIVE, SWKBD_FILES, load_swkbd, swkbd_path
    from .formats.rstb import yaz0_compress
    db = StateDB(cfg.paths.db)
    try:
        done = db.done_lines(SWKBD_ARCHIVE)
        ens = {(f, l): en for f, l, en in db._con.execute(
            "SELECT file, label, en FROM lines WHERE archive=? AND status='done'", (SWKBD_ARCHIVE,))}
    finally:
        db.close()
    n, found = 0, False
    for name in SWKBD_FILES:
        if not swkbd_path(romfs_root, "EUru", name).is_file():
            continue
        found = True
        msbt = load_swkbd(romfs_root, "EUru", name)
        changed = False
        for i, label in enumerate(msbt.labels):
            markup = done.get((name, label))
            if not markup:
                continue
            if not translation_valid(raw_to_markup(msbt.messages[i]), markup, ens.get((name, label), "")):
                print(f"warning: {SWKBD_ARCHIVE}/{name}:{label}: tags differ from the RU line, RU kept")
                continue
            msbt.messages[i] = markup_to_raw(markup)
            changed, n = True, n + 1
        if changed:
            dst = swkbd_path(mod_root, "EUru", name)
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(yaz0_compress(msbt.to_bytes()))
    return {SWKBD_ARCHIVE: n} if found else {}


def copy_assets(assets: Path, romfs_root: Path, mod_root: Path) -> dict:
    """Copy every file under `assets` to the same path in the mod. Returns {romfs path without
    .zs: (original, new) decompressed bytes} for the size table."""
    import zstandard
    sizes = {}
    if not assets.is_dir():
        return sizes
    dz = zstandard.ZstdDecompressor()
    for f in sorted(p for p in assets.rglob("*") if p.is_file()):
        rel = f.relative_to(assets)
        dst = mod_root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        data = f.read_bytes()
        dst.write_bytes(data)
        orig = romfs_root / rel
        if f.suffix == ".zs" and orig.is_file():
            new = len(dz.decompress(data, max_output_size=1 << 30))
            old = len(dz.decompress(orig.read_bytes(), max_output_size=1 << 30))
            sizes[rel.as_posix()[:-3]] = (old, new)
        elif not orig.is_file():
            print(f"warning: asset {rel} has no original in romfs")
    print(f"assets: {len(list(assets.rglob('*.*')))} files copied")
    return sizes


RSTB_PATH = Path("System/Resource/ResourceSizeTable.srsizetable")


def write_size_table(romfs_root: Path, mod_root: Path, sizes: dict):
    """Ships the game's size table with every grown Message archive's entry raised by its growth.

    sizes: {"LayoutMsg_EUru.sarc" (a Message archive) or "Model/X.Nin_NX_NVN" (a romfs path):
    (original, new) decompressed bytes}. The game sizes the load
    buffer from this table, so an archive larger than its entry crashes at boot.
    """
    src = romfs_root / RSTB_PATH
    if not src.is_file():
        print(f"warning: {src} not found, size table not patched")
        return
    table = load_rstb(src)
    for name, (orig, new) in sizes.items():
        key = name if "/" in name else f"Message/{name}"
        old = table.get(key)
        if old is None:
            print(f"warning: {key} not in the size table")
        elif new > orig:
            table.set(key, old + new - orig)
    dst = mod_root / RSTB_PATH
    dst.parent.mkdir(parents=True, exist_ok=True)
    save_rstb(dst, table)
