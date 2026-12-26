import shutil
from pathlib import Path

import pytest
import zstandard

from acnhua.build_mod import RSTB_PATH, build, load_overrides
from acnhua.config import Config, Ollama, Paths, Pilot
from acnhua.corpus import Entry
from acnhua.db import StateDB
from acnhua.formats.msbt import load_archive, markup_to_raw, raw_to_markup

SMALL = ["LayoutMsg", "Tutorials"]


def _dec(p):
    return zstandard.ZstdDecompressor().decompress(Path(p).read_bytes(), max_output_size=1 << 30)


@pytest.fixture()
def cfg(tmp_path, romfs_message):
    rom = tmp_path / "romfs"
    rom.mkdir()
    for a in SMALL:
        shutil.copy(romfs_message / f"{a}_EUru.sarc.zs", rom / f"{a}_EUru.sarc.zs")
    table = romfs_message.parent / RSTB_PATH
    (tmp_path / RSTB_PATH).parent.mkdir(parents=True)
    shutil.copy(table, tmp_path / RSTB_PATH)
    return Config(Paths(rom, tmp_path / "state" / "t.db", tmp_path / "mod" / "Message",
                        tmp_path / "g.txt",
                        tmp_path / "overrides.tsv", tmp_path / "r.txt", tmp_path / "assets"),
                  Ollama("http://x", 5, "a", "b", [0.2]), Pilot([], []))


def _first(cfg, archive="LayoutMsg"):
    arc = load_archive(cfg.paths.romfs_message / f"{archive}_EUru.sarc.zs")
    for f in sorted(arc):
        for lb, raw in zip(arc[f].labels, arc[f].messages):
            if "{" not in raw_to_markup(raw) and len(raw) > 2:
                return arc, f, lb, raw_to_markup(raw)
    raise AssertionError("no tagless message")


def _done(cfg, archive, f, label, uk):
    db = StateDB(cfg.paths.db)
    db.upsert_entries([Entry(archive, f, label, "en", "ru")])
    row = db._con.execute("select id from lines where label=? and file=?", (label, f)).fetchone()
    db.save_result(row[0], "done", uk, 1, "m", [], [])
    db.close()


def test_build_without_translations_is_identical(cfg):
    counts = build(cfg)
    assert counts == {a: 0 for a in SMALL}
    for a in SMALL:
        n = f"{a}_EUru.sarc.zs"
        assert _dec(cfg.paths.mod_out / n) == _dec(cfg.paths.romfs_message / n)


def test_build_replaces_only_done(cfg):
    arc, f, label, _ = _first(cfg)
    _done(cfg, "LayoutMsg", f, label, "Тест")
    assert build(cfg)["LayoutMsg"] == 1
    new = load_archive(cfg.paths.mod_out / "LayoutMsg_EUru.sarc.zs")
    for fn, m in arc.items():
        for i, (lb, raw) in enumerate(zip(m.labels, m.messages)):
            want = markup_to_raw("Тест") if (fn, lb) == (f, label) else raw
            assert new[fn].messages[i] == want
    assert _dec(cfg.paths.mod_out / "Tutorials_EUru.sarc.zs") == _dec(
        cfg.paths.romfs_message / "Tutorials_EUru.sarc.zs")


def test_override_wins(cfg):
    arc, f, label, ru = _first(cfg)
    _done(cfg, "LayoutMsg", f, label, "Тест")
    cfg.paths.overrides.write_text(f"LayoutMsg/{f}\t{label}\tВручну\\nдва\n", encoding="utf-8")
    assert load_overrides(cfg.paths.overrides) == {("LayoutMsg", f, label): "Вручну\nдва"}
    assert build(cfg)["LayoutMsg"] == 1
    new = load_archive(cfg.paths.mod_out / "LayoutMsg_EUru.sarc.zs")
    assert new[f].messages[new[f].labels.index(label)] == markup_to_raw("Вручну\nдва")


def test_override_invalid_ignored(cfg, capsys):
    arc, f, label, ru = _first(cfg)
    cfg.paths.overrides.write_text(
        f"LayoutMsg/{f}\t{label}\tЗ тегом{{115.0}}\n"
        f"LayoutMsg/{f}\tNO_SUCH_LABEL\tТекст\n", encoding="utf-8")
    counts = build(cfg)
    out = capsys.readouterr().out
    assert counts["LayoutMsg"] == 0
    assert out.lower().count("warning") == 2
    assert _dec(cfg.paths.mod_out / "LayoutMsg_EUru.sarc.zs") == _dec(
        cfg.paths.romfs_message / "LayoutMsg_EUru.sarc.zs")


def test_missing_overrides_file(tmp_path):
    assert load_overrides(tmp_path / "nope.tsv") == {}


def test_done_with_broken_tags_falls_back_to_ru(cfg, capsys):
    arc, f, label, ru = _first(cfg)
    _done(cfg, "LayoutMsg", f, label, "Тест{115.0}")      # RU line has no tags
    assert build(cfg)["LayoutMsg"] == 0
    out = capsys.readouterr().out
    assert "warning" in out and label in out and "RU kept" in out
    assert _dec(cfg.paths.mod_out / "LayoutMsg_EUru.sarc.zs") == _dec(
        cfg.paths.romfs_message / "LayoutMsg_EUru.sarc.zs")


def test_build_ships_size_table_raised_for_grown_archive(cfg):
    from acnhua.formats.rstb import load_rstb
    arc, f, label, ru = _first(cfg)
    _done(cfg, "LayoutMsg", f, label, "Д" * 3000)
    build(cfg)
    grown = len(_dec(cfg.paths.mod_out / "LayoutMsg_EUru.sarc.zs"))
    orig = len(_dec(cfg.paths.romfs_message / "LayoutMsg_EUru.sarc.zs"))
    assert grown > orig
    t = load_rstb(cfg.paths.mod_out.parent / RSTB_PATH)
    assert t.get("Message/LayoutMsg_EUru.sarc") >= grown
    assert t.get("Message/Tutorials_EUru.sarc") == load_rstb(
        cfg.paths.romfs_message.parent / RSTB_PATH).get("Message/Tutorials_EUru.sarc")


def test_translation_valid_allows_the_pipeline_differences():
    from acnhua.build_mod import translation_valid
    case = "{50.22:000000000200430402003004}"
    ru = "{50.0:020000cd}высок" + case + " стойк" + case
    # its own number of case tables and its own gender; none for an indeclinable name
    assert translation_valid(ru, "{50.0:010000cd}висок" + case + " бетонн" + case + " стійк" + case)
    assert translation_valid(ru, "{50.0:010000cd}барбекю")
    assert not translation_valid(ru, "висока стійка")                  # the gender tag lost
    # an EN insertion RU dropped may come back; any other extra tag may not
    assert translation_valid("Привет!", "Привіт, {110.6}!", "Hi, {110.6}!")
    assert not translation_valid("Привет!", "Привіт, {110.6}!", "Hi!")
    assert not translation_valid("Иди {0.3:0500}туда{0.3:ffff}", "Йди туди")
    # a song keeps syllable tags, their count is its own
    assert translation_valid("{100.12}ля{100.12}ля", "{100.12}ла{100.12}ла{100.12}ла")
    assert not translation_valid("{100.12}ля{100.12}ля", "ла-ла-ла")


def test_copy_assets(tmp_path):
    from acnhua.build_mod import copy_assets
    zc = zstandard.ZstdCompressor()
    (tmp_path / "a/Model").mkdir(parents=True)
    (tmp_path / "rom/Model").mkdir(parents=True)
    (tmp_path / "a/Model/X_EUru.bin.zs").write_bytes(zc.compress(b"12345678"))
    (tmp_path / "rom/Model/X_EUru.bin.zs").write_bytes(zc.compress(b"1234"))
    sizes = copy_assets(tmp_path / "a", tmp_path / "rom", tmp_path / "mod")
    assert sizes == {"Model/X_EUru.bin": (4, 8)}
    assert (tmp_path / "mod/Model/X_EUru.bin.zs").is_file()


def test_translation_valid_allows_en_page_breaks_where_ru_has_fewer():
    from acnhua.build_mod import translation_valid
    en, ru = "a{0.4}b{0.4}c", "а"
    assert translation_valid(ru, "а{0.4}б{0.4}в", en)
    assert not translation_valid(ru, "а{0.4}б{0.4}в{0.4}г", en)      # more than EN has
    assert not translation_valid("а{0.4}б", "а{0.4}б{0.4}в", "a{0.4}b")  # EN has no more than RU


def test_capitalisable_swaps_leading_ukrainian_i_for_latin_lookalike():
    from acnhua.build_mod import capitalisable
    tag = "{50.0:020000cd}"
    assert capitalisable(tag + "імперська скриня") == tag + "iмперська скриня"
    assert capitalisable("їдальня") == "ïдальня"
    assert capitalisable("автомат і стіл") == "автомат і стіл"     # only the first letter
    assert capitalisable(tag + "Автомат") == tag + "Автомат"


def test_translation_may_add_player_gender_variants():
    from acnhua.build_mod import translation_valid
    from acnhua.tags import encode_variants
    v = str(encode_variants(50, 6, "", ["в", "ла"]))
    assert translation_valid("Спасибо за письмо!", "Дякую, що написа" + v + "!")
    # but RU's own variant must not be lost, and no other variant tag may be added
    assert not translation_valid("Ты приш" + v, "Ти тут")
    assert not translation_valid("Привет", "Привіт" + str(encode_variants(50, 17, "", ["а", "б"])))
