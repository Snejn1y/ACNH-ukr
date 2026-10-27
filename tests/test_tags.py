import re
import time

from acnhua.formats.msbt import load_archive, raw_to_markup
from acnhua.tags import (EMPTY_FORM, GLUED_BEFORE, SPACE_IN_FORM, TAG_ORDER_BROKEN, VARIANT_LABELS, Masked, Tag,
                         common_prefix, decode_variants, encode_variants, mask, split_markup,
                         tags_reordered, unmask, variants_same_as_ru, word_stem)


def test_decode_player_gender():
    assert decode_variants(Tag(50, 6, "000002003004", False)) == ("", ["", "а"])


def test_decode_headed_types():
    assert decode_variants(Tag(50, 24, "120000cd04003e043904040030044f040000", False)) is not None
    t = Tag(50, 17, "0e0000cd04003e043904040030044f040000", False)
    assert decode_variants(t) == ("0e0000cd", ["ой", "ая", ""])
    # 50.9 head is always 2 bytes, even when it is 0000 (would also parse as an empty variant)
    t = Tag(50, 9, "000000000200300404003e043204", False)
    assert decode_variants(t) == ("0000", ["", "а", "ов"])


def test_decode_non_variant_tags():
    for t in [Tag(50, 0, "010000cd", False), Tag(50, 23, "01cd", False), Tag(50, 3, "", False),
              Tag(125, 0, "0000", False), Tag(110, 14, "", True),
              Tag(50, 6, "0000", False),          # only one variant
              Tag(50, 6, "0200", False),          # truncated
              Tag(50, 6, "02007b0002003004", False)]:  # '{' inside a variant
        assert decode_variants(t) is None, t


def test_variant_labels():
    assert VARIANT_LABELS[6] == "чол|жін"
    assert VARIANT_LABELS[22] == "наз|знах|дав|род"
    for ty, n in {5: 2, 6: 2, 7: 2, 9: 3, 17: 3, 22: 4, 24: 4}.items():
        assert len(VARIANT_LABELS[ty].split("|")) == n


def test_encode_decode_roundtrip_all_ru(corpus_ru_tags):   # усі теги 50.x з корпусу
    decoded = 0
    for t in corpus_ru_tags:
        d = decode_variants(t)
        if d:
            decoded += 1
            assert encode_variants(t.group, t.type, *d) == t
            assert len(d[1]) == len(VARIANT_LABELS[t.type].split("|")), t
    assert decoded > 1000


_GLUED_RE = re.compile(r"[A-Za-zЀ-ӿ']\{[0-9]+:")


def test_split_markup_roundtrip_all_ru(romfs_message):
    for path in sorted(romfs_message.glob("*_EUru.sarc.zs")):
        for msbt in load_archive(path).values():
            for raw in msbt.messages:
                mk = raw_to_markup(raw)
                assert "".join(map(str, split_markup(mk))) == mk
                m = mask(mk)
                assert unmask(m.text, m) == (mk, [])
                # mask moves the maximal stem: no letter is ever glued before {n:
                assert not _GLUED_RE.search(m.text), m.text


def test_split_markup():
    assert split_markup("a{50.3}b{/110.14}{125.0:0000}") == [
        "a", Tag(50, 3, "", False), "b", Tag(110, 14, "", True), Tag(125, 0, "0000", False)]
    assert split_markup("") == []


def test_mask_unmask_identity():
    ru = "Я смастерил{50.6:000002003004}\n{50.23:01cd}{125.0:0000}!"
    m = mask(ru)
    assert m.text == "Я {0:смастерил|смастерила}\n[[1]][[2]]!"
    assert unmask(m.text, m) == (ru, [])


def test_unmask_ukrainian_variants():
    m = mask("Я смастерил{50.6:000002003004}!")
    assert m.text == "Я {0:смастерил|смастерила}!"
    out, errs = unmask("Я {0:змайстрував|змайструвала}!", m)
    assert errs == []
    parts = split_markup(out)
    assert parts[0] == "Я змайструва" and parts[2] == "!"
    assert decode_variants(parts[1]) == ("", ["в", "ла"])


def test_unmask_reordered_placeholders():
    m = mask("{50.23:01cd}{125.0:0000} {115.0:00cd}")
    out, errs = unmask("[[2]] [[0]][[1]]", m)
    assert errs == [] and out == "{115.0:00cd} {50.23:01cd}{125.0:0000}"


def test_unmask_missing_placeholder():      # "[[1]]" відсутній → помилка "[[1]] x0"
    m = mask("Я смастерил{50.6:000002003004}\n{50.23:01cd}{125.0:0000}!")
    out, errs = unmask("Я {0:змайстрував|змайструвала}\n[[2]]!", m)
    assert out is None and any("[[1]] x0" in e for e in errs)


def test_unmask_duplicate_placeholder():    # "[[1]]" двічі → помилка
    m = mask("A{50.23:01cd}{125.0:0000}")
    out, errs = unmask("A[[0]][[1]][[1]]", m)
    assert out is None and any("[[1]] x2" in e for e in errs)


def test_unmask_bad_variant_count():        # "{0:в}" для 2-варіантного тегу → помилка, без винятку
    m = mask("Я смастерил{50.6:000002003004}!")
    out, errs = unmask("Я {0:змайстрував}!", m)
    assert out is None and errs
    out, errs = unmask("Я {0:змайстрував|змайструвала|змайструвало}!", m)
    assert out is None and errs


def test_unmask_unknown_placeholder():      # "[[7]]" якого немає → помилка
    m = mask("A{125.0:0000}")
    out, errs = unmask("A[[0]][[7]]", m)
    assert out is None and any("[[7]]" in e for e in errs)
    out, errs = unmask("A[[0]]{7:а|б}", m)
    assert out is None and any("{7:" in e for e in errs)


def test_unmask_wrong_placeholder_kind():
    m = mask("Я смастерил{50.6:000002003004}{125.0:0000}")
    out, errs = unmask("Я змайстрував[[0]]{1:а|б}", m)
    assert out is None and len(errs) >= 2


def test_unmask_stray_braces_and_brackets():
    m = mask("Я смастерил{50.6:000002003004}!")
    ok = "Я {0:змайстрував|змайструвала}"
    for bad in [ok + "! {", ok + "! }", ok + " [[x]]", ok + " ]]",
                "Я {0:змайстрував|{змайструвала}", ok + "{50.6}"]:
        out, errs = unmask(bad, m)
        assert out is None and errs, bad


def test_mask_returns_masked():
    m = mask("plain")
    assert m == Masked("plain", [])
    assert unmask("", m) == ("", [])  # emptiness is checked elsewhere; structure is fine


def test_unmask_rejects_bad_variant_chars():
    m = mask("Я смастерил{50.6:000002003004}!")
    for bad in ["Я {0:змайстрував\n|змайструвала}!", "Я {0:змайстрував|змайструвала\x00}!",
                "Я {0:змайстрував|змайструвала\t}!"]:
        out, errs = unmask(bad, m)
        assert out is None and errs, repr(bad)
    out, errs = unmask("Я {0:змайстрував|змайструвала}!", m)
    assert out is not None and not errs


def test_unmask_ascii_digit_index_only():
    m = mask("A{125.0:0000}")
    out, errs = unmask("A[[٠]]", m)       # arabic-indic digit zero
    assert out is None and errs
    out, errs = unmask("A[[0]]", m)
    assert errs == []


# ---------------------------------------------------------------- full-form variants (task 8b)

def test_word_stem_and_common_prefix():
    assert word_stem("Ты уже заметил") == "заметил"
    assert word_stem("Ну, кто-то") == "кто-то"
    assert word_stem("слово-") == "" and word_stem("Ну, ") == "" and word_stem("") == ""
    assert word_stem("слово\n") == ""                 # a line break ends the word
    assert common_prefix(["змайстрував", "змайструвала"]) == "змайструва"
    assert common_prefix(["сам", "сам"]) == "сам" and common_prefix(["", "а"]) == ""


def test_mask_full_forms():
    m = mask("Я смастерил{50.6:000002003004}!")
    assert m.text == "Я {0:смастерил|смастерила}!" and m.stems == ["смастерил"]
    assert m.ru_forms(0) == ["смастерил", "смастерила"]


def test_variant_stem_empty():
    t = encode_variants(50, 9, "0000", ["набор", "набора", "наборов"])
    m = mask(f"5 {t}!")
    assert m.text == "5 {0:набор|набора|наборов}!" and m.stems == [""]
    out, errs = unmask("5 {0:набір|набори|наборів}!", m)
    assert errs == []
    parts = split_markup(out)
    assert parts[0] == "5 наб" and decode_variants(parts[1]) == ("0000", ["ір", "ори", "орів"])
    # a tag right after another tag has no stem
    m2 = mask(f"x{{10.2}}{t}")
    assert m2.text == "x[[0]]{1:набор|набора|наборов}"


def test_variant_identical_forms():
    m = mask("Я смастерил{50.6:000002003004}!")
    out, errs = unmask("Я {0:сам|сам}!", m)
    assert errs == []
    parts = split_markup(out)
    assert parts[0] == "Я сам" and decode_variants(parts[1]) == ("", ["", ""])


def test_variant_same_as_ru_passes_with_soft_flag():
    from acnhua.checks import soft_flags
    t = encode_variants(50, 22, "", ["", "а", "у", "а"])
    ru = f"Риз и Сайрус{t}"
    m = mask(ru)
    assert m.text == "Риз и {0:Сайрус|Сайруса|Сайрусу|Сайруса}"
    out, errs = unmask("Різ і {0:Сайрус|Сайруса|Сайрусу|Сайруса}", m)
    assert errs == [] and out == f"Різ і Сайрус{t}"
    assert variants_same_as_ru(ru, out)
    assert "variants_same_as_ru" in soft_flags("Reese and Cyrus", out, [], ru=ru)
    other, errs = unmask("Різ і {0:Кір|Кіра|Кірові|Кіра}", m)
    assert errs == [] and not variants_same_as_ru(ru, other)
    assert "variants_same_as_ru" not in soft_flags("Reese and Cyrus", other, [], ru=ru)


def test_variant_copied_ru_word_is_soft_not_hard():
    ru = "Я смастерил{50.6:000002003004}!"
    out, errs = unmask("Я {0:смастерил|смастерила}!", mask(ru))
    assert errs == [] and out == ru and variants_same_as_ru(ru, out)


def test_variant_empty_form_is_error_unless_ru_empty():
    m = mask("Я смастерил{50.6:000002003004}!")
    out, errs = unmask("Я {0:змайстрував|}!", m)
    assert out is None and errs == [f"{{0:…}} {EMPTY_FORM}"]
    m = mask("A {50.6:00000000}B")                        # stem "" + variants "" -> forms empty
    assert m.text == "A {0:|}B"
    out, errs = unmask("A {0:|}B", m)
    assert errs == [] and out == "A {50.6:00000000}B"
    t = encode_variants(50, 9, "0000", ["", "а", "ов"])  # first RU form empty (no stem)
    m = mask(f"{t} x")
    assert m.text == "{0:|а|ов} x"
    out, errs = unmask("{0:|и|ів} x", m)
    assert errs == [] and out is not None


def test_ru_letters_inside_forms_is_hard_error():
    from acnhua.checks import hard_errors
    m = mask("Я смастерил{50.6:000002003004}!")
    assert "ru_letters" in hard_errors("Я {0:объявил|оголосила}!", m.text)
    assert hard_errors("Я {0:оголосив|оголосила}!", m.text) == []


# ---------------------------------------------------------------- tag order (final review #7)

C_START, C_END = "{0.3:0500}", "{0.3:ffff}"


def test_unmask_color_end_before_start_is_error():
    m = mask(f"Это {C_START}важно{C_END}!")
    out, errs = unmask("Це [[1]]важливо[[0]]!", m)
    assert out is None and len(errs) == 1
    assert TAG_ORDER_BROKEN in errs[0] and errs[0].startswith("[[1]]")
    out, errs = unmask("Це [[0]]важливо[[1]]!", m)
    assert errs == [] and out == f"Це {C_START}важливо{C_END}!"


def test_unmask_closing_before_opener_is_error():
    m = mask("Раз{10.5:0100} два{/10.5} три")
    out, errs = unmask("Раз[[1]] два[[0]] три", m)
    assert out is None and TAG_ORDER_BROKEN in errs[0]


def test_unmask_other_reorder_is_allowed_and_flagged():
    ru = "Раз{10.2} два{20.1:0300} три"
    out, errs = unmask("Раз[[1]] два[[0]] три", mask(ru))
    assert errs == [] and out == "Раз{20.1:0300} два{10.2} три"
    assert tags_reordered(ru, out)
    assert not tags_reordered(ru, "Раз{10.2} два {20.1:0300}три")
    # two colour runs swapped as whole runs: no end before a start -> allowed, only reordered
    ru2 = f"{C_START}a{C_END} {{0.3:0300}}b{C_END}"
    out, errs = unmask("[[2]]б[[3]] [[0]]а[[1]]", mask(ru2))
    assert errs == [] and tags_reordered(ru2, out)


def test_unmask_order_violation_already_in_ru_is_tolerated():
    ru = f"a{C_END} b{C_START}c"                            # RU itself starts with an end
    out, errs = unmask("а[[0]] б[[1]]в", mask(ru))
    assert errs == []


# ---------------------------------------------------------------- fix round 1

def test_letters_glued_before_forms_is_error():
    m = mask("Я смастерил{50.6:000002003004}!")
    for bad in ["Я змайстру{0:змайстрував|змайструвала}!",      # stem written twice
                "Я змай{0:стрував|струвала}!",                   # split by hand: same rule
                "Я з'{0:їв|їла}!"]:
        out, errs = unmask(bad, m)
        assert out is None and errs == [f"{{0:…}} {GLUED_BEFORE}"], bad
    out, errs = unmask("Я {0:змайстрував|змайструвала}!", m)
    assert errs == [] and out is not None
    out, errs = unmask("Я…{0:змайстрував|змайструвала}!", m)   # punctuation before is fine
    assert errs == []


def test_space_at_form_edge_is_error():
    m = mask("Я смастерил{50.6:000002003004}!")
    for bad in ["Я {0: змайстрував|змайструвала}!", "Я {0:змайстрував |змайструвала}!",
                "Я {0:змайстрував|   }!"]:
        out, errs = unmask(bad, m)
        assert out is None and errs == [f"{{0:…}} {SPACE_IN_FORM}"], bad
    out, errs = unmask("Я {0:зробив би|зробила б}!", m)          # inner space is fine
    assert errs == []
    t = encode_variants(50, 24, "0e0000cd", ["один ", "одну ", "одно ", ""])   # RU edge space
    m = mask(f"x {t}раз")
    out, errs = unmask("x {0:один |одну |одне |}раз", m)
    assert errs == []


def test_word_stem_linear_on_long_runs():
    text = "а" * 20000
    t0 = time.perf_counter()
    assert word_stem(text) == text
    m = mask(text + "{50.6:000002003004}")
    assert time.perf_counter() - t0 < 0.5
    assert m.stems == [text]
    assert word_stem("кто-то") == "кто-то" and word_stem("a--b") == "b" and word_stem("-b") == "b"
