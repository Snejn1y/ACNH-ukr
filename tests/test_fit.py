import json

from acnhua.corpus import Entry
from acnhua.db import StateDB
from acnhua.fit import Fit, apply_fit
from acnhua.wrap import rewrap

# a toy font: "ш" twice as wide as any other letter
FIT = Fit({c: 10 for c in "абвгдеіклмнопрстуAB "} | {"ш": 20}, {"TalkX": (60, 2)})


def test_measure_and_rewrap_in_font_units():
    assert FIT.measure("аш") == 30
    assert FIT.measure("Ж") == 20                      # unknown glyph counts as the widest
    assert rewrap("аа шш бб", 50, FIT.measure) == "аа\nшш\nбб"    # 20+10+40 > 50
    assert rewrap("аа бб вв", 50, FIT.measure) == "аа бб\nвв"


def test_limits_window_or_own_lines():
    # a boxed archive: its window, unless the original itself was wider / longer
    assert FIT.limits("TalkX", "ab", "аб") == (60, 2)
    assert FIT.limits("TalkX", "AAAAAAAA", "аб") == (80, 2)        # EN wider: its width
    # an over-long RU line does not widen the window (RU has some); more RU lines still count
    assert FIT.limits("TalkX", "ab", "аааааааа\nб\nв") == (60, 3)
    # elsewhere: the string's own longest EN/RU line and line count
    assert FIT.limits("String", "AB AB", "абв") == (50, 1)


def test_apply_fit_rewraps_done_lines_and_flags_overflow(tmp_path):
    db = StateDB(tmp_path / "t.db")
    db.upsert_entries([Entry("TalkX", "f", "a", "a\nb", "а\nб"),
                       Entry("TalkX", "f", "b", "a\nb", "а\nб"),
                       Entry("TalkX", "f", "c", "a", "а")])
    ids = [r[0] for r in db._con.execute("SELECT id FROM lines ORDER BY id")]
    db.save_result(ids[0], "done", "аа\nбб вв", 1, "m", ["too_long"], [])
    db.save_result(ids[1], "done", "аа бб вв гг дд ее кк", 1, "m", [], [])
    db.save_result(ids[2], "done", "аа бб", 1, "m", [], [])            # single line: kept
    db.close()
    r = apply_fit(tmp_path / "t.db", FIT)
    assert r == {"done": 3, "rewrapped": 2, "too_long": 1}
    db = StateDB(tmp_path / "t.db")
    got = {i: (uk, json.loads(f)) for i, uk, f in db._con.execute("SELECT id, uk, flags FROM lines")}
    db.close()
    assert got[ids[0]] == ("аа бб\nвв", [])                          # fits now: flag dropped
    assert got[ids[1]] == ("аа бб\nвв гг\nдд ее\nкк", ["too_long"])  # 4 lines, window has 2
    assert got[ids[2]] == ("аа бб", [])


def test_apply_fit_since_touches_only_lines_updated_since(tmp_path):
    db = StateDB(tmp_path / "t.db")
    db.upsert_entries([Entry("TalkX", "f", "a", "a\nb", "а\nб"),
                       Entry("TalkX", "f", "b", "a\nb", "а\nб")])
    ids = [r[0] for r in db._con.execute("SELECT id FROM lines ORDER BY id")]
    for i in ids:
        db.save_result(i, "done", "аа\nбб вв", 1, "m", [], [])
    with db._con:
        db._con.execute("UPDATE lines SET updated='2000-01-01T00:00:00' WHERE id=?", (ids[0],))
    db.close()
    r = apply_fit(tmp_path / "t.db", FIT, since="2020-01-01")
    assert r["done"] == 1 and r["rewrapped"] == 1
    db = StateDB(tmp_path / "t.db")
    got = dict(db._con.execute("SELECT id, uk FROM lines"))
    db.close()
    assert got[ids[0]] == "аа\nбб вв" and got[ids[1]] == "аа бб\nвв"


def test_apply_fit_keeps_select_lists(tmp_path):
    # STR_Select_*: every line is one choice / phrase; its line breaks are not wrapping
    db = StateDB(tmp_path / "t.db")
    db.upsert_entries([Entry("String", "STR_Select_Talk", "a", "aa a\nbb b", "аа а\nбб б")])
    (i,) = db._con.execute("SELECT id FROM lines").fetchone()
    db.save_result(i, "done", "аа а\nбб бб", 1, "m", [], [])
    db.close()
    apply_fit(tmp_path / "t.db", FIT)
    db = StateDB(tmp_path / "t.db")
    assert db._con.execute("SELECT uk FROM lines").fetchone()[0] == "аа а\nбб бб"
    db.close()


def test_apply_fit_keeps_villager_phrase_lists(tmp_path):
    # TalkNNpc labels *_a / *_b: every line is one alternative phrase
    db = StateDB(tmp_path / "t.db")
    db.upsert_entries([Entry("TalkX", "f", "010_a", "a\nb", "а\nб")])
    (i,) = db._con.execute("SELECT id FROM lines").fetchone()
    db.save_result(i, "done", "аа\nбб", 1, "m", [], [])
    db.close()
    apply_fit(tmp_path / "t.db", FIT)
    db = StateDB(tmp_path / "t.db")
    assert db._con.execute("SELECT uk FROM lines").fetchone()[0] == "аа\nбб"
    db.close()


def test_apply_fit_keeps_bulletin_board_layout(tmp_path):
    # Bbs/* notices: a "★ title ★" line, then text; re-wrapping would merge the title
    db = StateDB(tmp_path / "t.db")
    # the window is 6 letters wide (own EN/RU lines), so a plain re-wrap would give "аа бб"
    db.upsert_entries([Entry("System", "Bbs/Bbs_EventNotice", "x_Msg", "aaaaaa\nb", "аааааа\nб")])
    (i,) = db._con.execute("SELECT id FROM lines").fetchone()
    db.save_result(i, "done", "аа\nбб", 1, "m", [], [])
    db.close()
    apply_fit(tmp_path / "t.db", FIT)
    db = StateDB(tmp_path / "t.db")
    assert db._con.execute("SELECT uk FROM lines").fetchone()[0] == "аа\nбб"
    db.close()


def test_rewrap_keeps_line_break_after_pause_tag():
    # EN "I caught a squid!{pause}\nIt's off the hook!": the joke starts its own line
    uk = "аа бб!{10.0:0a00}\nвв гг дд ее"            # "!" is not in the toy font: 20
    assert rewrap(uk, 70, FIT.measure) == "аа бб!{10.0:0a00}\nвв гг\nдд ее"
    assert rewrap("аа бб!{10.0:0a00} вв гг", 200, FIT.measure) == "аа бб!{10.0:0a00} вв гг"


def test_letters_are_measured_in_their_own_font():
    letter = Fit({"а": 7}, {"Mail": (70, 6)})
    fit = Fit(FIT.widths, FIT.caps, letter)
    assert fit.face("Mail") is letter and fit.face("TalkX") is fit and FIT.face("Mail") is FIT


def test_width_keeps_room_for_insertions():
    from acnhua.fit import ITEM, NAME
    assert FIT.width("аа {110.1}") == 30 + NAME
    assert FIT.width("{125.0:0000}") == ITEM
    assert FIT.width("а{110.0}") == 10 + FIT.measure("…")
    assert FIT.width("а{40.2:00cd0000}{0.3:ffff}") == 10


def test_balloon_width_ignores_a_wider_english_line():
    fit = Fit({"a": 10, "A": 10, "б": 10}, {"Tutorials": (60, 3)})
    assert fit.limits("Tutorials", "AAAAAAAA", "б") == (60, 3)
