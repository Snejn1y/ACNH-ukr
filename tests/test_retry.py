from acnhua.corpus import Entry
from acnhua.db import Selector, StateDB
from acnhua.retry import TAGS_ROUND, requeue_failed, requeue_tags
from acnhua.translate import run

from test_translate import _cfg, _hermetic_cwd, fake_llm_returning   # noqa: F401 (fixture)

C = "{0.3:0500}"
END = "{0.3:ffff}"


def _seed(cfg):
    db = StateDB(cfg.paths.db)
    db.upsert_entries([Entry("A", "f", "t", f"Go to {C}Nook's{END} now", f"Иди в {C}магазин{END}"),
                       Entry("A", "f", "u", "Bye", "Пока"),
                       Entry("A", "f", "v", "Hi", "Привет")])
    ids = [r[0] for r in db._con.execute("SELECT id FROM lines ORDER BY id")]
    db.save_result(ids[0], "done", f"Йди {C}до{END} крамниці", 3, "lapa-iq4",
                   ["tags_auto_placed"], [])
    db.save_result(ids[1], "done", "Бувай", 1, "lapa-iq4", [], [])
    db.save_result(ids[2], "failed", None, 3, "lapa-iq4", ["last_error:x"], [])
    db.close()
    return ids


def _row(cfg, id_):
    db = StateDB(cfg.paths.db)
    r = db._con.execute("SELECT status, uk FROM lines WHERE id=?", (id_,)).fetchone()
    note = db.review_note(id_)
    db.close()
    return r, note


def test_requeue_tags_keeps_translation_and_adds_note(tmp_path):
    cfg = _cfg(tmp_path)
    ids = _seed(cfg)
    assert requeue_tags(cfg.paths.db) == 1
    (status, uk), note = _row(cfg, ids[0])
    assert status == "pending" and uk.startswith("Йди")
    assert "Йди до крамниці" in note and "маркери" in note and "{" not in note
    assert _row(cfg, ids[1])[0][0] == "done"
    db = StateDB(cfg.paths.db)
    assert db._con.execute("SELECT round FROM reviews").fetchall() == [(TAGS_ROUND,)]
    db.close()


def test_failed_retry_keeps_the_old_translation(tmp_path):
    cfg = _cfg(tmp_path)
    ids = _seed(cfg)
    requeue_tags(cfg.paths.db)
    requeue_failed(cfg.paths.db)
    llm = fake_llm_returning("без маркерів")       # every attempt loses the markers
    run(cfg, Selector(["A"], []), None, llm=llm, charset=None, context=False)
    assert _row(cfg, ids[0])[0] == ("done", f"Йди {C}до{END} крамниці")
    assert _row(cfg, ids[2])[0][0] == "done"        # "Hi" has no tags: the retry succeeds
    assert "RU (шаблон розмітки)" in llm.calls[1]["user"] or "EN (шаблон" in llm.calls[0]["user"]
    assert all("[[0]]" in c["user"] for c in llm.calls if "маркери" in c["user"])


def test_retry_writes_a_better_translation(tmp_path):
    cfg = _cfg(tmp_path)
    ids = _seed(cfg)
    requeue_tags(cfg.paths.db)
    run(cfg, Selector(["A"], []), None, llm=fake_llm_returning("Йди до [[0]]Nook[[1]] зараз"),
        charset=None, context=False)
    (status, uk), _ = _row(cfg, ids[0])
    assert status == "done" and uk == f"Йди до {C}Nook{END} зараз"


def test_fix_colour_space_and_tag_problems():
    from acnhua.retry import fix_colour_space, tag_problems
    assert fix_colour_space(f"Йди до{C} Nook{END}!") == f"Йди до {C}Nook{END}!"
    assert fix_colour_space(f"{C} Nook{END}") == f" {C}Nook{END}"
    assert fix_colour_space(f"a {C}b{END}") == f"a {C}b{END}"
    assert tag_problems("фото{110.0}графій") == {"glued"}
    assert tag_problems("фото {110.0} графій") == set()
    assert tag_problems(f"це {C}{END} тут") == {"empty"}


def test_requeue_broken(tmp_path):
    from acnhua.retry import requeue_broken
    cfg = _cfg(tmp_path)
    db = StateDB(cfg.paths.db)
    db.upsert_entries([Entry("A", "f", "a", f"Go {C}Nook{END}", f"Иди {C}Нук{END}"),
                       Entry("A", "f", "b", "photo of {110.0}", "фото {110.0}"),
                       Entry("A", "f", "c", f"Hi {C}x{END}", f"Привет {C}x{END}")])
    ids = [r[0] for r in db._con.execute("SELECT id FROM lines ORDER BY id")]
    db.save_result(ids[0], "done", f"Йди{C} Нук{END}", 1, "m", [], [])
    db.save_result(ids[1], "done", "фото{110.0}графія", 1, "m", [], [])
    db.save_result(ids[2], "done", f"Привіт {C}{END}x", 1, "m", [], [])
    db.close()
    assert requeue_broken(cfg.paths.db) == (1, 2)
    assert _row(cfg, ids[0])[0] == ("done", f"Йди {C}Нук{END}")
    (status, uk), note = _row(cfg, ids[1])
    assert status == "pending" and uk == "фото{110.0}графія" and "посеред слова" in note
    assert "порожнім" in _row(cfg, ids[2])[1]


def test_requeue_stand_ins(tmp_path):
    from acnhua.retry import requeue_stand_ins
    cfg = _cfg(tmp_path)
    db = StateDB(cfg.paths.db)
    db.upsert_entries([Entry("A", "f", "a", "Hi, {110.6}!", "Привет, {110.6}!"),
                       Entry("A", "f", "b", "Hi!", "Привет!")])
    ids = [r[0] for r in db._con.execute("SELECT id FROM lines ORDER BY id")]
    db.save_result(ids[0], "failed", None, 3, "m", ["last_error:stand_in"], [])
    db.save_result(ids[1], "failed", None, 3, "m", ["last_error:ru_copy"], [])
    db.close()
    assert requeue_stand_ins(cfg.paths.db) == 1
    (status, uk), note = _row(cfg, ids[0])
    assert status == "pending" and uk is None and note.startswith("у попередніх спробах")
    assert _row(cfg, ids[1])[0][0] == "failed"
