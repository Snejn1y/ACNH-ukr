from acnhua.corpus import Entry
from acnhua.critters import critters_glossary, gather, normalize
from acnhua.db import StateDB
from acnhua.series import SeriesEntry, save_series


def test_normalize():
    assert normalize("Павуки", "паук") == "павук"                 # plural group -> one animal
    assert normalize("Морські зірки", "x") == "морська зірка"     # adjective follows the noun
    assert normalize("Щука звичайна", "щука") == "щука"
    assert normalize("Короп", "сазан") == "короп"                 # lower case like RU
    assert normalize("Короп", "Сазан") == "Короп"
    assert normalize("Garra rufa", "x") is None                   # Latin: no game name
    assert normalize("Сомоподібні", "x") is None                  # a family, not an animal


def _db(tmp_path):
    db = StateDB(tmp_path / "t.db")
    db.upsert_entries([
        Entry("String", "Item/STR_ItemName_31_Fish", "a", "{50.0:000103cd}pike", "{50.0:020000cd}щука"),
        Entry("String", "Item/STR_ItemName_30_Insect", "b", "frost moth", "морозная моль"),
        Entry("String", "Item/STR_ItemName_00_Ftr", "c", "chair", "стул")])
    db.close()
    return tmp_path / "t.db"


def fake_fetch(query):
    def b(name, item, **kw):
        return {"name": {"value": name}, "item": {"value": item},
                **{k: {"value": v} for k, v in kw.items()}}
    if "VALUES ?name" not in query:                          # the animal check
        return {"results": {"bindings": [{"item": {"value": "http://wd/Q1"}}]}}
    if "@en" in query:
        return {"results": {"bindings": [b("pike", "http://wd/Q1", ukwiki="Щука звичайна"),
                                         b("frost moth", "http://wd/Q9", uk="Морозна квітка")]}}
    return {"results": {"bindings": [b("щука", "http://wd/Q1", ukwiki="Щука звичайна")]}}


def test_gather_marks_sources_and_drops_non_animals(tmp_path):
    got = {e.term: e for e in gather(_db(tmp_path), tmp_path / "none.xnb", fetch=fake_fetch)}
    assert set(got) == {"pike", "frost moth"}                # critter files only
    assert got["pike"].ru == "щука" and got["pike"].proposal == got["pike"].chosen == "щука"
    assert got["pike"].examples == "Вікідані EN+RU: Щука звичайна"
    assert got["frost moth"].proposal == "" and got["frost moth"].examples == "джерел немає"
    assert not got["pike"].reviewed


def test_glossary_takes_reviewed_names_only(tmp_path):
    path = tmp_path / "c.tsv"
    save_series(path, [SeriesEntry("pike", 0, "", "щука", "щука", "щука", True, True),
                       SeriesEntry("frost moth", 0, "", "", "x", "морозна міль", True, False)])
    assert critters_glossary(path) == {"pike": "щука"}
