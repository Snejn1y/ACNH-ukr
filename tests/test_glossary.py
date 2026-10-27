from acnhua.glossary import load_glossary, terms_in


def test_load_glossary(tmp_path):
    p = tmp_path / "g.txt"
    p.write_text("# c\n\nIsland = Острів\nNook Miles = Нук-милі\n", encoding="utf-8")
    assert load_glossary(p) == {"Island": "Острів", "Nook Miles": "Нук-милі"}


def test_terms_in_longest_first():
    g = {"Nook Miles": "A", "Nook Miles+": "B"}
    r = terms_in("Spend Nook Miles+ now", g)
    assert list(r) == ["Nook Miles+"]
    r = terms_in("Nook Miles and Nook Miles+", g)
    assert list(r) == ["Nook Miles+", "Nook Miles"]


def test_terms_case_insensitive_word_bounds():
    g = {"island": "острів"}
    assert terms_in("Welcome to the ISLAND!", g) == {"island": "острів"}
    assert terms_in("The islander waves", g) == {}
