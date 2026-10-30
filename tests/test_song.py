from acnhua.corpus import Entry
from acnhua.song import add_syllable_tags, is_song, strip_song

SONG_RU = "{0.2:4b00}{100.12}Буш{100.12}прит,{100.12} штур{100.12}вал!{0.2:6400}"


def test_is_song_and_strip():
    assert is_song(SONG_RU) and not is_song("{100.12}Раз")
    assert strip_song(SONG_RU) == "{0.2:4b00}Бушприт, штурвал!{0.2:6400}"


def test_syllable_tags_on_ukrainian():
    t = "{100.12}"
    assert add_syllable_tags("{0.2:4b00}Моя сім'я!{0.2:6400}") == \
        f"{{0.2:4b00}}{t}Мо{t}я {t}сі{t}м'я!{{0.2:6400}}"
    assert add_syllable_tags("в морі") == f"{t}в {t}мо{t}рі"
    assert add_syllable_tags("ура") == f"{t}у{t}ра"


def test_song_line_translated_without_syllable_tags(tmp_path):
    from test_translate import _cfg, fake_llm_returning
    from acnhua.translate import translate_entry
    llm = fake_llm_returning("Щогла!")
    e = Entry("TalkSNpc", "kpp/Song/X", "001", "{0.2:4b00}{100.12}Mi{100.12}zzen{100.12}mast{100.12}!{0.2:6400}",
              SONG_RU)
    r = translate_entry(e, _cfg(tmp_path), {}, [], llm=llm)
    assert "100.12" not in llm.calls[0]["system"] + llm.calls[0]["user"]
    assert r.status == "done" and r.uk == "{0.2:4b00}{100.12}Щог{100.12}ла!{0.2:6400}"
    assert "RU (шаблон" not in llm.calls[0]["user"]
