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


def test_rewrap_keeps_the_break_after_a_page_heading():
    s = "Подія: {0.3:0100}Обон{0.3:ffff}\nВідзначається в Японії.{0.4}{0.3:0100}Карта{0.3:ffff}\nТут видно острів."
    assert rewrap(s, 60) == s


def test_rewrap_still_joins_a_coloured_word_inside_a_sentence():
    s = "{0.3:0100}Ведучий{0.3:ffff}\nграє як завжди."
    assert rewrap(s, 60) == "{0.3:0100}Ведучий{0.3:ffff} грає як завжди."


def test_rewrap_keeps_the_break_before_small_print():
    s = "Ім'я підходить?\n{0.2:4b00}{0.3:0600}Усім має бути комфортно.{0.3:ffff}{0.2:6400}"
    assert rewrap(s, 90) == s
    s = "{0.2:4b00}Місце печатки{0.2:6400}\n{0.3:0100}Тиха лавка{0.3:ffff}"
    assert rewrap(s, 90) == s


def test_rewrap_joins_a_size_change_inside_a_sentence():
    assert rewrap("четверте\n{0.2:4b00}чи шосте{0.2:6400} число", 60) == "четверте {0.2:4b00}чи шосте{0.2:6400} число"


def _w(s):
    from acnhua.tags import Tag, split_markup
    return len(visible_text(s)) + 4 * sum(isinstance(t, Tag) and t.group == 110 and t.type == 1
                                          for t in split_markup(s))


def _name(s):
    return "{110.1}" in s


def test_rewrap_leaves_text_after_a_name_to_the_game():
    s = "аа бб\nвв {110.1} гг\nдд ее жж"
    assert rewrap(s, 5, len, _w, _name) == "аа бб\nвв {110.1} гг дд ее жж"
    assert rewrap(s, 5, len, _w) == "аа бб\nвв\n{110.1}\nгг дд\nее жж"      # a window: room is kept


def test_split_pages_breaks_between_sentences():
    from acnhua.wrap import split_pages
    s = "Аа бб.\nВв гг\nдд ее.{10.2} {40.2:00cd0000}Жж\nзз ии."
    assert split_pages(s, 6, 3, _w) == "Аа бб.\nВв гг\nдд ее.{10.2}{0.4}{40.2:00cd0000}Жж зз\nии."
    assert split_pages("Аа бб.\nВв гг.", 6, 3, _w) == "Аа бб.\nВв гг."
    assert split_pages("аа бб\nвв гг\nдд ее\nжж", 6, 3, _w) == "аа бб\nвв гг\nдд ее\nжж"   # one sentence


def test_rewrap_keeps_the_score_line_and_the_starred_title():
    t = "Бали: {90.8:0000}. Ранг: {140.4:00cd}.\n☆Порада☆\nаа бб\nвв"
    assert rewrap(t, 100) == "Бали: {90.8:0000}. Ранг: {140.4:00cd}.\n☆Порада☆\nаа бб вв"


def test_rewrap_keeps_a_list_of_insertions():
    t = "Товари\nдня\n{50.3}{125.0:0000}\n{50.3}{125.0:0100}"
    assert rewrap(t, 100) == "Товари дня\n{50.3}{125.0:0000}\n{50.3}{125.0:0100}"
    t = "{110.8}{110.0}\n{110.8}{110.0}\nаа\nбб{0.4}вв"
    assert rewrap(t, 100) == "{110.8}{110.0}\n{110.8}{110.0}\nаа бб{0.4}вв"


def test_rewrap_joins_a_single_insertion_line():
    assert rewrap("аа\n{125.0:0000}\nбб", 100) == "аа {125.0:0000} бб"
