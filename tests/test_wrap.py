from acnhua.checks import visible_text
from acnhua.wrap import rewrap


def test_rewrap_respects_tags():
    assert rewrap("{40.2:00cd0000}аааа бббб вввв", 9) == "{40.2:00cd0000}аааа бббб\nвввв"


def test_rewrap_keeps_page_breaks():
    assert rewrap("аа бб вв{0.4}гг дд ее", 5) == "аа бб\nвв{0.4}гг дд\nее"


def test_rewrap_long_word_kept():
    assert rewrap("абвгдежзик аб", 5) == "абвгдежзик\nаб"


def test_rewrap_rewraps_existing_newlines():
    assert rewrap("аа\nбб\nвв", 8) == "аа бб вв"


def test_rewrap_variant_tag_counts_longest():
    t = "{50.6:000002003004}"   # variants "", "а"
    assert rewrap(f"аб{t} вв", 3) == f"аб{t}\nвв"
    assert rewrap(f"аб{t} вв", 6) == f"аб{t} вв"


def test_rewrap_tag_never_split_and_zero_width():
    out = rewrap("аа {110.14} бб{/110.14} вв", 5)
    assert "{110.14}" in out and "{/110.14}" in out
    assert all(len(visible_text(l)) <= 5 for l in out.split("\n"))


def test_rewrap_trailing_newline_preserved():
    assert rewrap("аа бб\n{0.4}вв", 10) == "аа бб\n{0.4}вв"


def test_rewrap_leading_newline_preserved():
    assert rewrap("\nаа бб", 10) == "\nаа бб"


def test_rewrap_none_keeps_single_line():
    assert rewrap("аа бб вв гг дд", None) == "аа бб вв гг дд"
    assert rewrap("аа\nбб{0.4}вв\nгг", None) == "аа бб{0.4}вв гг"


def test_is_multiline():
    from acnhua.wrap import is_multiline
    assert not is_multiline("Happy birthday!", "С днем рождения!")
    assert is_multiline("Pick a resident\nto move.", "Кто должен переехать?")
    assert is_multiline("Pick one.", "Кто должен\nпереехать?")
    assert not is_multiline("a{0.4}b", "в{0.4}г")
