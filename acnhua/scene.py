"""Scene context for dialogue lines: who speaks and the neighbouring lines of the same file.

A Talk* file is one scene (a conversation, answer choices after the question). Every line gets the
speaker (gender: "я хотів/хотіла"); short lines ("It's going great.", an answer choice) also get
the lines around them and the Ukrainian of the ones before, because alone they mean little. The
A/B test showed no gain from neighbours on long lines, only a slower and sometimes broken answer."""
from .checks import prompt_en

SCENE_ARCHIVES = ("TalkNNpc", "TalkSNpc", "TalkObj", "TalkSys", "TalkFtr")
BEFORE, AFTER = 2, 1
SHORT = 60    # visible EN characters up to which a line gets its neighbours
_MAX_CHARS = 300

# TalkNNpc/<B|G><n>_<code>/...: villagers by personality (B = he, G = she)
PERSONALITIES = {
    "Bo": "лінивий: невимушений, добродушний, любить поїсти й поспати",
    "Ha": "спортивний: енергійний, гучний, весь час про тренування",
    "Ko": "буркотливий: старший, різкуватий, любить побурчати",
    "Zk": "самовпевнений: галантний, вишуканий, трохи пихатий",
    "Fu": "звичайна: лагідна, ввічлива, спокійна",
    "Ge": "життєрадісна: дуже емоційна, захоплена, часто вигукує",
    "An": "як старша сестра: прямолінійна, турботлива, трохи грубувата",
    "Ot": "пихата: зверхня, вишукана, говорить манірно",
}
_GENDER = {"m": "чоловічому", "f": "жіночому"}
_SNPC_NAME = "Npc/STR_SNpcName|"


def speaker(archive: str, file: str, names=()) -> str:
    """'Хто говорить' for the prompt; '' when the file does not tell."""
    top = file.split("/", 1)[0]
    if archive == "TalkNNpc" and len(top) > 3 and top[0] in "BG":
        trait = PERSONALITIES.get(top.split("_", 1)[-1])
        if trait is None:
            return ""
        who = "житель" if top[0] == "B" else "жителька"
        rid = _GENDER["m" if top[0] == "B" else "f"]
        return f"{who}, характер {trait}; про себе говорить у {rid} роді"
    if archive == "TalkSNpc":
        for e in names:
            if e.key == _SNPC_NAME + top:
                rid = _GENDER.get(e.gender)
                tail = f"; про себе говорить у {rid} роді" if rid else ""
                return f"{e.chosen or e.en} ({e.en}){tail}"
    return ""


def _one_line(markup: str) -> str:
    text = " ".join(prompt_en(markup).split())
    return text if len(text) <= _MAX_CHARS else text[:_MAX_CHARS] + "…"


def scene_context(db, row, names=()) -> str:
    """The prompt block for a Talk* row; '' for other archives."""
    if row.archive not in SCENE_ARCHIVES:
        return ""
    parts = []
    who = speaker(row.archive, row.file, names)
    if who:
        parts.append(f"Хто говорить: {who}.")
    lines = []
    before, after = [], []
    if len(_one_line(row.en)) <= SHORT:
        before, after = db.scene_lines(row.id, row.archive, row.file, BEFORE, AFTER)
    if before:
        lines.append("Перед цим:")
        for en, uk in before:
            lines.append(f"- EN: {_one_line(en)}"
                         + (f"\n  UK (уже перекладено): {_one_line(uk)}" if uk else ""))
    if after:
        lines.append("Далі:")
        lines += [f"- EN: {_one_line(en)}" for en in after]
    if lines:
        parts.append("Сусідні репліки цієї сцени (лише щоб зрозуміти, хто що каже; "
                     "не перекладай їх):\n" + "\n".join(lines))
    return "\n\n".join(parts)
