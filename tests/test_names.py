from acnhua.build_mod import override_valid
from acnhua.corpus import Entry
from acnhua.db import StateDB
from acnhua.names import (
    NAME_FILES, SPECIAL_FILE, apply_names, init_names, load_names, missing_special_names,
    prompt_names, save_names, NameEntry)
from acnhua.names_markup import build_name_markup, fallback_forms
from acnhua.tags import encode_variants

M = str(encode_variants(50, 22, "", ["", "а", "у", "а"]))
F = str(encode_variants(50, 22, "", ["а", "у", "е", "ы"]))
VIL, SPC = NAME_FILES


def _db(tmp_path, rows):
    path = tmp_path / "t.db"
    db = StateDB(path)
    db.upsert_entries([Entry("String", f, l, en, ru) for f, l, en, ru in rows])
    db.close()
    return path


def _row(path, label):
    db = StateDB(path)
    try:
        return db._con.execute(
            "select status,uk,model,flags,ru from lines where label=?", (label,)).fetchone()
    finally:
        db.close()


def _gl(tmp_path, text="# c\nBlathers = Блезерс\nisland = острів\n"):
    p = tmp_path / "glossary.txt"
    p.write_bytes(text.encode("utf-8"))
    return p


def test_init_renamed_needs_model(tmp_path):
    db = _db(tmp_path, [(VIL, "p1", "Puddles", f"Ренат{F}")])
    names = tmp_path / "names.tsv"
    init_names(db, names, _gl(tmp_path))
    e = load_names(names)[0]
    assert e.base == e.chosen == "" and e.attention == "ru_renamed: Рената"
    assert e.forms == [] and e.forms_by == "fallback"
    assert apply_names(db, load_names(names)) == (0, 1)
    st, uk, model, flags, _ = _row(db, "p1")
    assert st == "failed" and "name_build:" in flags


def test_init_creates_entries_with_base_gender_and_forms(tmp_path):
    db = _db(tmp_path, [(VIL, "k1", "Katrina", f"Катрин{F}")])
    names = tmp_path / "names.tsv"
    assert init_names(db, names, _gl(tmp_path)) == (1, 0)
    e = load_names(names)[0]
    assert e.key == f"{VIL}|k1" and e.file == VIL and e.label == "k1"
    assert e.base == e.chosen == "Катріна" and e.source == "base" and e.gender == "f"
    assert e.forms == [fallback_forms("Катріна", "f", ["Катріна", "Катріну", "Катріне", "Катріни"])]
    assert e.forms_by == "fallback" and e.pun == "" and e.reviewed is False


def test_init_seeds_from_glossary_and_removes_lines(tmp_path):
    db = _db(tmp_path, [(SPC, "owl", "Blathers", f"Блезерс{M}")])
    names, gl = tmp_path / "names.tsv", _gl(tmp_path)
    assert init_names(db, names, gl) == (1, 1)
    e = load_names(names)[0]
    assert e.chosen == "Блезерс" and e.source == "glossary"
    assert gl.read_bytes().decode("utf-8") == "# c\nisland = острів\n"


def test_init_keeps_owner_work(tmp_path):
    db = _db(tmp_path, [(SPC, "owl", "Blathers", f"Блезерс{M}")])
    names, gl = tmp_path / "names.tsv", _gl(tmp_path)
    init_names(db, names, gl)
    es = load_names(names)
    es[0].chosen, es[0].source, es[0].reviewed, es[0].pun = "Базікус", "owner", True, "Базікус"
    save_names(names, es)
    assert init_names(db, names, gl) == (0, 0)
    assert load_names(names) == es


def test_load_tolerates_bom_crlf(tmp_path):
    db = _db(tmp_path, [(VIL, "k1", "Katrina", f"Катрин{F}"), (SPC, "owl", "Blathers", f"Блезерс{M}")])
    names = tmp_path / "names.tsv"
    init_names(db, names, _gl(tmp_path))
    es = load_names(names)
    text = names.read_bytes().decode("utf-8-sig")
    names.write_bytes(b"\xef\xbb\xbf" + text.replace("\n", "\r\n").encode("utf-8") + b"\r\n\r\n")
    assert load_names(names) == es
    assert load_names(tmp_path / "none.tsv") == []


def _quoted_entries():
    return [NameEntry(f"{SPC}|a", "Blathers", f"Блезерс{M}", "Блезерс", "Сонько", 'як "сон"',
                      "Блезерс", "base", [["Блезерс", "Блезерса", "Блезерсу", "Блезерса"]],
                      "fallback", "m", False, ""),
            NameEntry(f"{SPC}|b", "Cc", "", "Сі", "-", '"сон"', "Сі", "base", [], "model", "",
                      True, "ru_renamed: x")]


def test_save_has_bom_for_excel(tmp_path):
    names = tmp_path / "names.tsv"
    save_names(names, _quoted_entries())
    assert names.read_bytes().startswith(b"\xef\xbb\xbf")
    assert load_names(names) == _quoted_entries()      # quotes survive our own round trip


def test_load_excel_saves(tmp_path):
    names = tmp_path / "names.tsv"
    save_names(names, _quoted_entries())
    lines = names.read_bytes().decode("utf-8-sig").splitlines()
    # Excel opens our file (reads quoted fields) and saves it: quotes doubled, field wrapped, CRLF
    def excel_cell(c):
        if len(c) >= 2 and c[0] == c[-1] == '"':
            c = c[1:-1].replace('""', '"')
        return '"' + c.replace('"', '""') + '"' if '"' in c else c
    excel = ["\t".join(excel_cell(c) for c in line.split("\t")) for line in lines]
    text = "\r\n".join(excel) + "\r\n"
    for enc in ("cp1251", "utf-16", "utf-16-be", "utf-8-sig"):
        data = text.encode(enc)
        if enc == "utf-16-be":
            data = b"\xfe\xff" + data
        names.write_bytes(data)
        assert load_names(names) == _quoted_entries(), enc


def test_load_wrong_encoding_says_so(tmp_path):
    import pytest
    from acnhua.names import NamesFileError
    names = tmp_path / "names.tsv"
    names.write_bytes(b"key\ten\n\x98\x98\tx\n")
    with pytest.raises(NamesFileError, match="encoding"):
        load_names(names)


def test_save_atomic_no_tmp_left(tmp_path):
    names = tmp_path / "names.tsv"
    save_names(names, [])
    assert sorted(p.name for p in tmp_path.iterdir()) == ["names.tsv"]


def test_apply_writes_done_rows_and_build_valid(tmp_path):
    ru = {"k1": f"Катрин{F}", "owl": f"Блезерс{M}", "tn": f"Том{M} Нук{M}"}
    db = _db(tmp_path, [(VIL, "k1", "Katrina", ru["k1"]), (SPC, "owl", "Blathers", ru["owl"]),
                        (SPC, "tn", "Tom Nook", ru["tn"])])
    names = tmp_path / "names.tsv"
    init_names(db, names, _gl(tmp_path))
    es = load_names(names)
    assert apply_names(db, es) == (3, 0)
    for e in es:
        st, uk, model, flags, r = _row(db, e.label)
        assert st == "done" and model == "glossary"
        assert uk == build_name_markup(r, e.chosen, e.forms) and override_valid(r, uk)


def test_apply_bad_entry_marked_failed(tmp_path):
    ru = f"Том{M} Нук{M}"
    db = _db(tmp_path, [(SPC, "tn", "Tom Nook", ru)])
    names = tmp_path / "names.tsv"
    init_names(db, names, _gl(tmp_path))
    es = load_names(names)
    es[0].chosen = "Нукус"
    assert apply_names(db, es) == (0, 1)
    st, uk, model, flags, _ = _row(db, "tn")
    assert st == "failed" and "name_build:" in flags


def test_apply_writes_only_changed_rows(tmp_path, monkeypatch):
    import acnhua.db
    db = _db(tmp_path, [(SPC, "owl", "Blathers", f"Блезерс{M}"), (SPC, "tn", "Tom Nook", f"Том{M} Нук{M}")])
    names = tmp_path / "names.tsv"
    init_names(db, names, _gl(tmp_path))
    es = load_names(names)
    es[1].chosen = "Нукус"                      # fails to build
    clock = iter(f"2026-10-28T00:00:{i:02d}" for i in range(60))
    monkeypatch.setattr(acnhua.db, "_now", lambda: next(clock))

    def updated():
        s = StateDB(db)
        try:
            return dict(s._con.execute("select label, updated from lines"))
        finally:
            s.close()
    assert apply_names(db, es) == (1, 1)
    first = updated()
    assert apply_names(db, es) == (1, 1)         # nothing changed: no row touched
    assert updated() == first
    es[0].chosen = "Базікус"
    es[0].forms = [["Базікус", "Базікуса", "Базікусу", "Базікуса"]]
    assert apply_names(db, es) == (1, 1)
    now = updated()
    assert now["owl"] != first["owl"] and now["tn"] == first["tn"]


def _e(en, chosen, label="x", file=VIL, forms=None, ru=""):
    return NameEntry(f"{file}|{label}", en, ru, chosen, "", "", chosen, "base", forms or [], "fallback",
                     "", False, "")


def test_prompt_names_matching():
    es = [_e("Tom Nook", "Том Нук"), _e("Nook", "Нук"), _e("Apple", "Яблучко")]
    assert prompt_names("Tom Nook's shop", es) == {"Tom Nook": "Том Нук"}
    assert prompt_names("apple pie", es) == {}
    assert prompt_names("Apple said", es) == {"Apple": "Яблучко"}
    f = [["Блезерс", "Блезерса", "Блезерсу", "Блезерса"]]
    got = prompt_names("Hi Blathers", [_e("Blathers", "Блезерс", forms=f, ru=f"Блезерс{M}")])
    assert got == {"Blathers": "Блезерс (знах. Блезерса, дав. Блезерсу, род. Блезерса)"}


def test_missing_special_names():
    f = [["Блезерс", "Блезерса", "Блезерсу", "Блезерса"]]
    es = [_e("Blathers", "Блезерс", "owl", SPC, f, f"Блезерс{M}"), _e("Cyrano", "Сірано", "a")]
    assert missing_special_names("Hi Blathers", "Привіт, Блезерсу", es) == []
    assert missing_special_names("Hi Blathers", "Привіт", es) == ["Blathers"]
    assert missing_special_names("Hi Cyrano", "Привіт", es) == []


def test_missing_special_names_skips_names_inside_glossary_terms():
    es = [_e("K.K.", "К. К.", "kk", SPC)]
    terms = ["K.K. Slider"]
    assert missing_special_names("K.K. Slider plays", "Грає Слайдер", es, terms) == []
    assert missing_special_names("k.k. slider plays", "Грає Слайдер", es, terms) == []
    assert missing_special_names("K.K. Slider plays", "Грає Слайдер", es) == ["K.K."]
    # one occurrence outside the term is still checked
    assert missing_special_names("K.K. is K.K. Slider", "Грає Слайдер", es, terms) == ["K.K."]


def test_init_and_apply_table_inside_whitespace_word(tmp_path):
    ru = f"Варт{M}-мл."
    db = _db(tmp_path, [(VIL, "w1", "Wart Jr.", ru)])
    names = tmp_path / "names.tsv"
    init_names(db, names, _gl(tmp_path))
    e = load_names(names)[0]
    assert e.chosen == "Варт-мл." and e.forms == [["Варт", "Варта", "Варту", "Варта"]]
    assert apply_names(db, [e]) == (1, 0)
    st, uk, *_ = _row(db, "w1")
    assert st == "done" and uk == ru and override_valid(ru, uk)
