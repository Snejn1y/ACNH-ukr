"""Critter glossary: real Ukrainian names of the game's insects, fish and sea creatures.

These are real species, so their names are looked up, not made up: Wikidata (by the EN and by the
RU name: Nintendo's Russian uses the biological names) and, when it is there, the Ukrainian
translation of Stardew Valley (ref/stardew, not in git). The sources are only proposals: the owner
reviews `critters.tsv` on the glossary page. Reviewed names are binding glossary terms everywhere
(item names, "… model", dialogue).

The file has the series.tsv columns: term = EN name, examples = what the sources say,
ru = RU name, count unused.
"""
import json
import re
import urllib.parse
import urllib.request
from pathlib import Path

from .checks import visible_text
from .db import StateDB
from .names_markup import ru_nominative
from .series import SeriesEntry, _model_ok, load_series, save_series

CRITTERS_FILE = "critters.tsv"
CRITTER_FILES = ("Item/STR_ItemName_30_Insect", "Item/STR_ItemName_31_Fish",
                 "Item/STR_ItemName_32_DiveFish")
SDV_OBJECTS = "ref/stardew/0100E65002BB8000/romfs/Content/Data/ObjectInformation.xnb"
SPARQL = "https://query.wikidata.org/sparql"
_UA = "acnh-ua-glossary/0.1 (personal translation project)"
_COMMON_WORDS = re.compile(r"\s+(звичайн(ий|а|е)|європейськ(ий|а|е))$", re.I)

CRITTER_SYSTEM = """Ти — професійний локалізатор відеогри Animal Crossing: New Horizons українською мовою.

Завдання: назва тварини з гри (комаха, риба чи морська істота). Напиши, як цей вид чи цю тварину справді називають українською: загальновживана назва в однині, з малої літери.
- Зміст бери з англійської назви. Російська назва — лише підказка, який це вид: не переписуй російських слів українськими літерами.
- Якщо українська назва виду невідома, дай простий точний опис українською.
- Відповідь — лише назва, без пояснень і лапок.

Приклади (вигадані, не з гри):
Тварина: glowfin perch (рос. светлоперый окунь) → світлоперий окунь
Тварина: marsh hopper (рос. болотный прыгун) → болотяний стрибун"""


def critter_rows(db_path) -> list:
    """[(file, EN, RU nominative)] of the critter name strings."""
    db = StateDB(db_path)
    try:
        rows = db._con.execute(
            f"SELECT file,en,ru FROM lines WHERE archive='String' AND file IN "
            f"({','.join('?' * len(CRITTER_FILES))}) ORDER BY file,id", CRITTER_FILES).fetchall()
    finally:
        db.close()
    return [(f, visible_text(en).strip(), ru_nominative(ru).strip()) for f, en, ru in rows]


def sdv_names(path=SDV_OBJECTS) -> dict:
    """{en lower: Ukrainian} from Stardew Valley's ObjectInformation.xnb (uncompressed XNB)."""
    p = Path(path)
    if not p.is_file():
        return {}
    text = p.read_bytes().decode("utf-8", "ignore")
    out = {}
    # each value: Name/price/edibility/type/DisplayName/...; a length byte may precede Name
    for name, display in re.findall(r"([A-Za-z' .-]+)/-?\d+/-?\d+/[^/]+/([^/]+)/", text):
        out[name.lower()] = display
        out[name[1:].lower()] = out.get(name[1:].lower(), display)
    return out


def _sparql(names, lang, fetch) -> dict:
    """{name lower: [{item, uk, ukwiki}]}: taxa whose label or alias in `lang` is the name."""
    variants = set()
    for n in names:
        variants |= {n, n.lower(), n[:1].upper() + n[1:]}
    vals = " ".join(json.dumps(v, ensure_ascii=False) + "@" + lang for v in sorted(variants))
    q = f"""SELECT ?name ?item ?uk ?ukwiki WHERE {{
      VALUES ?name {{ {vals} }}
      {{ ?item rdfs:label ?name }} UNION {{ ?item skos:altLabel ?name }}
      ?item wdt:P31/wdt:P279* wd:Q16521 .
      OPTIONAL {{ ?item rdfs:label ?uk FILTER(lang(?uk)="uk") }}
      OPTIONAL {{ ?s schema:about ?item; schema:isPartOf <https://uk.wikipedia.org/>;
                  schema:name ?ukwiki }}
    }}"""
    hits = fetch(q)["results"]["bindings"]
    # RU names also fit plants ("мокрица", "белянка"): keep animals only; a separate query,
    # the parent-taxon walk times out inside the search one
    items = sorted({b["item"]["value"].rsplit("/", 1)[1] for b in hits})
    animals = set()
    if items:
        q = ("SELECT ?item WHERE { VALUES ?item { " + " ".join("wd:" + i for i in items)
             + " } ?item wdt:P171+ wd:Q729 . hint:Prior hint:gearing \"forward\" . }")
        animals = {b["item"]["value"] for b in fetch(q)["results"]["bindings"]}
    out = {}
    for b in hits:
        if b["item"]["value"] in animals:
            out.setdefault(b["name"]["value"].lower(), []).append(
                {k: b[k]["value"] for k in ("item", "uk", "ukwiki") if k in b})
    return out


def _fetch(query: str) -> dict:
    req = urllib.request.Request(
        SPARQL, data=urllib.parse.urlencode({"query": query}).encode(),
        headers={"User-Agent": _UA, "Accept": "application/sparql-results+json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.load(r)


def _uk_name(hit: dict):
    title = hit.get("ukwiki")
    if title:
        return re.sub(r"\s*\(.*\)$", "", title)
    uk = hit.get("uk")
    return uk if uk and re.search(r"[а-яіїєґ]", uk, re.I) else None


def _nominative(m, word: str, pos: str):
    """The dictionary's nominative `pos` reading of the word (plural preferred), or None."""
    # the Ukrainian dictionary marks no case on the singular nominative
    ps = [p for p in m.parse(word.lower())
          if pos in p.tag and (p.tag.case in (None, "nomn"))]
    return next((p for p in ps if "plur" in p.tag), ps[0] if ps else None)


def normalize(name: str, ru: str = ""):
    """A source's name as a game name: singular, without "звичайний", lower case like RU.
    None when it is no name of one animal (Latin, a family like "Сомоподібні")."""
    from .morph import _analyzer
    if not name or not re.search(r"[а-яіїєґ]", name, re.I):
        return None
    name = _COMMON_WORDS.sub("", name.strip())
    m = _analyzer()
    if m:
        words = name.split()
        nouns = [_nominative(m, w, "NOUN") for w in words]
        head = next((i for i, p in enumerate(nouns) if p is not None), None)
        if head is None:
            return None                            # adjectives only: a family, not an animal
        hp = nouns[head]
        if "plur" in hp.tag:
            sing = next((f for f in hp.lexeme if f.tag.case in (None, "nomn") and "plur" not in f.tag),
                        None)
            if sing is None:
                return None
            out = []
            for i, w in enumerate(words):
                adj = _nominative(m, w, "ADJF")
                if i == head:
                    out.append(sing.word)
                elif adj is not None and "plur" in adj.tag:
                    f = next((f for f in adj.lexeme if f.tag.case in (None, "nomn") and
                              f.tag.gender == sing.tag.gender and "plur" not in f.tag), None)
                    out.append(f.word if f else w)
                else:
                    out.append(w)
            name = " ".join(out)
    if ru[:1].islower():
        name = name[:1].lower() + name[1:]
    return name


def gather(db_path, sdv_path=SDV_OBJECTS, fetch=_fetch) -> list:
    """SeriesEntry per critter with what the sources say and a proposal from them."""
    rows = critter_rows(db_path)
    sdv = sdv_names(sdv_path)
    by_en = _sparql([r[1] for r in rows], "en", fetch)
    by_ru = _sparql([r[2] for r in rows], "ru", fetch)
    out = []
    for _, en, ru in rows:
        en_hits = {h["item"]: _uk_name(h) for h in by_en.get(en.lower(), [])}
        ru_hits = {h["item"]: _uk_name(h) for h in by_ru.get(ru.lower(), [])}
        found = []                                 # (source, name), most trusted first
        if sdv.get(en.lower()):
            found.append(("Stardew", sdv[en.lower()]))
        found += [("Вікідані EN+RU", v) for k, v in en_hits.items() if k in ru_hits and v]
        found += [("Вікідані RU", v) for k, v in ru_hits.items() if v and k not in en_hits]
        found += [("Вікідані EN", v) for k, v in en_hits.items() if v and k not in ru_hits]
        seen, notes, proposal = set(), [], ""
        for src, v in found:
            if v in seen:
                continue
            seen.add(v)
            notes.append(f"{src}: {v}")
            proposal = proposal or normalize(v, ru) or ""
        out.append(SeriesEntry(en, 0, "; ".join(notes) or "джерел немає", ru, proposal,
                               proposal, True, False))
    return out


def init_critters(db_path, path=CRITTERS_FILE, sdv_path=SDV_OBJECTS, fetch=_fetch) -> int:
    """Add critters not in critters.tsv yet (the owner's entries are kept). Returns added."""
    have = load_series(path)
    known = {e.term for e in have}
    new = [e for e in gather(db_path, sdv_path, fetch) if e.term not in known]
    save_series(path, have + new)
    return len(new)


def propose_critters(cfg, path=CRITTERS_FILE, llm=None) -> int:
    """The model proposes a name for every critter no source named. Returns how many are left."""
    if llm is None:
        from .names_propose import one_line_chat
        llm = one_line_chat
    o = cfg.ollama
    for e in load_series(path):
        if e.proposal or e.chosen:
            continue
        user = f"Тварина: {e.term} (рос. {e.ru}) →"
        answer = (llm(o.url, o.primary, CRITTER_SYSTEM, user, 0.2, o.timeout) or "").strip()
        answer = answer.splitlines()[0].split("→")[-1].strip(" «»\"'.") if answer else ""
        if not _model_ok(answer, "") or "Тварина" in answer:
            print(f"[critters] {e.term}: no usable answer ({answer[:40]!r})", flush=True)
            continue
        entries = load_series(path)
        for d in entries:
            if d.term == e.term and not d.chosen:
                d.proposal = d.chosen = answer
                d.examples = "джерел немає — пропозиція моделі"
        save_series(path, entries)
    return sum(1 for e in load_series(path) if not e.chosen)


def critters_glossary(path=CRITTERS_FILE) -> dict:
    """{EN: Ukrainian} binding terms: only names the owner reviewed."""
    return {e.term: e.chosen for e in load_series(path) if e.reviewed and e.use and e.chosen}
