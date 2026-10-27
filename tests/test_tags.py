from acnhua.formats.msbt import load_archive, raw_to_markup
from acnhua.tags import (TAG_ORDER_BROKEN, VARIANT_LABELS, VARIANTS_COPIED, Masked, Tag,
                         decode_variants, encode_variants, mask, split_markup, tags_reordered,
                         unmask)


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


def test_split_markup_roundtrip_all_ru(romfs_message):
    for path in sorted(romfs_message.glob("*_EUru.sarc.zs")):
        for msbt in load_archive(path).values():
            for raw in msbt.messages:
                mk = raw_to_markup(raw)
                assert "".join(map(str, split_markup(mk))) == mk
                m = mask(mk)
                assert unmask(m.text, m, reject_ru_variants=False) == (mk, [])


def test_split_markup():
    assert split_markup("a{50.3}b{/110.14}{125.0:0000}") == [
        "a", Tag(50, 3, "", False), "b", Tag(110, 14, "", True), Tag(125, 0, "0000", False)]
    assert split_markup("") == []


def test_mask_unmask_identity():
    ru = "Я смастерил{50.6:000002003004}\n{50.23:01cd}{125.0:0000}!"
    m = mask(ru)
    assert m.text == "Я смастерил{0:|а}\n[[1]][[2]]!"
    assert unmask(m.text, m, reject_ru_variants=False) == (ru, [])


def test_unmask_ukrainian_variants():
    m = mask("Я смастерил{50.6:000002003004}!")
    out, errs = unmask("Я змайструва{0:в|ла}!", m)
    assert errs == [] and decode_variants(split_markup(out)[1]) == ("", ["в", "ла"])


def test_unmask_reordered_placeholders():
    m = mask("{50.23:01cd}{125.0:0000} {115.0:00cd}")
    out, errs = unmask("[[2]] [[0]][[1]]", m)
    assert errs == [] and out == "{115.0:00cd} {50.23:01cd}{125.0:0000}"


def test_unmask_missing_placeholder():      # "[[1]]" відсутній → помилка "[[1]] x0"
    m = mask("Я смастерил{50.6:000002003004}\n{50.23:01cd}{125.0:0000}!")
    out, errs = unmask("Я змайструва{0:в|ла}\n[[2]]!", m)
    assert out is None and any("[[1]] x0" in e for e in errs)


def test_unmask_duplicate_placeholder():    # "[[1]]" двічі → помилка
    m = mask("A{50.23:01cd}{125.0:0000}")
    out, errs = unmask("A[[0]][[1]][[1]]", m)
    assert out is None and any("[[1]] x2" in e for e in errs)


def test_unmask_bad_variant_count():        # "{0:в}" для 2-варіантного тегу → помилка, без винятку
    m = mask("Я смастерил{50.6:000002003004}!")
    out, errs = unmask("Я змайструва{0:в}!", m)
    assert out is None and errs
    out, errs = unmask("Я змайструва{0:в|ла|ло}!", m)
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
    for bad in ["Я змайструва{0:в|ла}! {", "Я змайструва{0:в|ла}! }", "Я змайструва{0:в|ла} [[x]]",
                "Я змайструва{0:в|ла} ]]", "Я змайструва{0:в|{ла}", "Я змайструва{0:в|ла}{50.6}"]:
        out, errs = unmask(bad, m)
        assert out is None and errs, bad


def test_mask_returns_masked():
    m = mask("plain")
    assert m == Masked("plain", [])
    assert unmask("", m) == ("", [])  # emptiness is checked elsewhere; structure is fine


def test_unmask_rejects_bad_variant_chars():
    m = mask("Я смастерил{50.6:000002003004}!")
    for bad in ["Я змайструва{0:в\n|ла}!", "Я змайструва{0:в|ла\x00}!", "Я змайструва{0:в|ла\t}!"]:
        out, errs = unmask(bad, m)
        assert out is None and errs, repr(bad)
    out, errs = unmask("Я змайструва{0:в|ла}!", m)
    assert out is not None and not errs


def test_unmask_ascii_digit_index_only():
    m = mask("A{125.0:0000}")
    out, errs = unmask("A[[٠]]", m)       # arabic-indic digit zero
    assert out is None and errs
    out, errs = unmask("A[[0]]", m)
    assert errs == []


# ---------------------------------------------------------------- RU variants copied (final review #1)

def test_unmask_rejects_variants_copied_from_ru():
    m = mask("Я смастерил{50.6:000002003004}!")
    out, errs = unmask("Я змайстрував{0:|а}!", m)        # RU endings glued to a UA base
    assert out is None
    assert errs == ["{0:…} variants copied from RU — write Ukrainian endings"]
    m3 = mask("{50.9:000000000200300404003e043204} x")  # {0:|а|ов}
    assert m3.text == "{0:|а|ов} x"
    out, errs = unmask("{0:|а|ов} x", m3)
    assert out is None and VARIANTS_COPIED in errs[0]
    out, errs = unmask("{0:|и|ів} x", m3)
    assert errs == [] and out is not None


def test_unmask_all_empty_variants_not_a_copy():
    m = mask("A{50.6:00000000}B")                        # {0:|}
    assert m.text == "A{0:|}B"
    out, errs = unmask("A{0:|}B", m)
    assert errs == [] and out == "A{50.6:00000000}B"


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
