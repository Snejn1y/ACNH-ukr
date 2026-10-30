from acnhua.corpus import Entry
from acnhua.db import Selector, StateDB
from acnhua.names import NameEntry
from acnhua.prompt import build_messages
from acnhua.scene import scene_context, speaker
from acnhua.tags import Masked


def _name(key, en, chosen, gender):
    return NameEntry(key, en, "", "", "", "", chosen, "", [], "model", gender, True, "")


def test_speaker_villager_personality_and_gender():
    assert "жителька" in speaker("TalkNNpc", "G2_Ge/Approach/X")
    assert "жіночому" in speaker("TalkNNpc", "G2_Ge/Approach/X")
    s = speaker("TalkNNpc", "B1_Bo/Approach/X")
    assert "лінивий" in s and "чоловічому" in s


def test_speaker_special_npc_from_names():
    names = [_name("Npc/STR_SNpcName|owl", "Blathers", "Блатерс", "m")]
    assert speaker("TalkSNpc", "owl/SP_owl_11", names).startswith("Блатерс (Blathers)")
    assert speaker("TalkSNpc", "Event/SP_Ceremony", names) == ""
    assert speaker("TalkSys", "SYS_Door", names) == ""


def test_scene_context_neighbours_and_done_ukrainian(tmp_path):
    db = StateDB(tmp_path / "t.db")
    db.upsert_entries([Entry("TalkSNpc", "owl/S", f"00{i}", f"{{0.4}}Line\n{i}", "ru")
                       for i in range(5)] + [Entry("TalkSNpc", "owl/T", "000", "Other", "ru")])
    rows = db.next_pending(Selector(["TalkSNpc"], []), 10)
    db.save_result(rows[1].id, "done", "Рядок 1", 1, "m", [], [])
    ctx = scene_context(db, rows[3], [_name("Npc/STR_SNpcName|owl", "Blathers", "Блатерс", "m")])
    assert "Хто говорить: Блатерс" in ctx
    assert "EN: Line 1\n  UK (уже перекладено): Рядок 1" in ctx
    assert "EN: Line 2" in ctx and "UK" not in ctx.split("EN: Line 2")[1].split("Далі")[0]
    assert "Line 0" not in ctx and "Далі:\n- EN: Line 4" in ctx
    assert "Other" not in ctx
    assert scene_context(db, rows[0]).count("EN:") == 1    # nothing before the first line
    db.close()


def test_scene_context_only_for_talk(tmp_path):
    db = StateDB(tmp_path / "t.db")
    db.upsert_entries([Entry("String", "Item/X", "a", "Chair", "Стул"),
                       Entry("String", "Item/X", "b", "Table", "Стол")])
    assert scene_context(db, db.next_pending(Selector(["String"], []), 10)[1]) == ""
    db.close()


def test_prompt_puts_context_first():
    e = Entry("TalkSNpc", "owl/S", "1", "Hello", "Привет")
    e.context = "Хто говорить: Блатерс."
    _, user = build_messages(e, Masked("", []), {}, None, True)
    assert user.startswith("Хто говорить: Блатерс.\n\nПереклади лише цей рядок:\n\nEN:")


def test_long_lines_get_the_speaker_only(tmp_path):
    db = StateDB(tmp_path / "t.db")
    long_en = "This line is long enough to be understood on its own, without the lines around it."
    db.upsert_entries([Entry("TalkNNpc", "B1_Bo/X", "000", "Hi", "ru"),
                       Entry("TalkNNpc", "B1_Bo/X", "001", long_en, "ru")])
    ctx = scene_context(db, db.next_pending(Selector(["TalkNNpc"], []), 10)[1])
    assert ctx.startswith("Хто говорить: житель") and "Сусідні" not in ctx
    db.close()
