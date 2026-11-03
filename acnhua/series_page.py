"""Review pages of the word lists (series.tsv, critters.tsv); same look as the name page."""
import json

from .names_page import CSS

JS = r"""
const FILTERS = [
  ['new', 'не переглянуті', e => !e.reviewed],
  ['empty', 'без перекладу', e => e.use && !e.chosen],
  ...(C.use ? [['off', 'не потрібні', e => !e.use]] : []),
  ['all', 'усі', () => true],
];
let entries = [], filter = 'new', query = '';
const list = document.getElementById('list');

function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (k === 'class') el.className = v; else if (k in el) el[k] = v; else el.setAttribute(k, v);
  }
  for (const c of kids.flat()) if (c != null) el.append(c);
  return el;
}

async function api(path, body) {
  let r;
  try {
    r = await fetch(path, body === undefined ? {} : {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
  } catch (x) {
    throw new Error('немає зв’язку з програмою, перевірте чорне вікно');
  }
  let j = {};
  try { j = await r.json(); } catch (x) {}
  if (!r.ok) throw new Error(j.error || 'помилка ' + r.status);
  return j;
}

function updateProgress() {
  const done = entries.filter(e => e.reviewed).length;
  document.getElementById('prog').textContent = 'переглянуто ' + done + ' з ' + entries.length;
  document.getElementById('fill').style.width = (entries.length ? 100 * done / entries.length : 0) + '%';
}

function card(e) {
  const root = h('div', {class: 'card' + (e.reviewed ? ' done' : '')});
  const st = h('span', {class: 'st'});
  const chosen = h('input', {type: 'text', value: e.chosen, placeholder: 'як писати українською'});
  const use = h('input', {type: 'checkbox', checked: !e.use});
  const rev = h('input', {type: 'checkbox', checked: e.reviewed});
  async function save(body) {
    st.className = 'st busy'; st.textContent = 'зберігаю…';
    try {
      Object.assign(e, await api('/api/' + C.kind + '/' + encodeURIComponent(e.term), body));
      st.className = 'st ok'; st.textContent = 'збережено';
      root.classList.toggle('done', e.reviewed);
      chosen.value = e.chosen; use.checked = !e.use; rev.checked = e.reviewed;
      updateProgress();
    } catch (x) {
      st.className = 'st err'; st.textContent = x.message;
    }
  }
  chosen.addEventListener('change', () => save({chosen: chosen.value}));
  use.addEventListener('change', () => save({use: !use.checked}));
  rev.addEventListener('change', () => save({reviewed: rev.checked}));
  root.append(
    h('div', {class: 'head'}, h('b', {}, e.term), C.use ? h('span', {class: 'muted'}, e.count + ' назв') : null),
    h('div', {class: 'cols'},
      h('div', {},
        h('label', {class: 'k'}, C.examples), h('div', {}, e.examples),
        h('label', {class: 'k', style: 'margin-top:6px'}, 'у російській'),
        h('div', {class: 'muted'}, e.ru)),
      h('div', {},
        h('label', {class: 'k'}, C.chosen), chosen,
        e.proposal && e.proposal !== e.chosen
          ? h('small', {class: 'muted'}, 'пропозиція моделі: ' + e.proposal) : null)),
    h('div', {class: 'foot'},
      h('label', {class: 'rev'}, rev, 'Переглянуто'),
      C.use ? h('label', {class: 'rev'}, use, 'Не потрібен (модель перекладає слово сама)') : null,
      st));
  return root;
}

function draw() {
  const f = FILTERS.find(x => x[0] === filter)[2], q = query.trim().toLowerCase();
  const shown = entries.filter(e => f(e) && (!q ||
    [e.term, e.examples, e.ru, e.chosen].some(s => (s || '').toLowerCase().includes(q))));
  list.replaceChildren(...(shown.length ? shown.map(card)
    : [h('div', {class: 'empty'}, 'Нічого не знайдено.')]));
  document.getElementById('shown').textContent = 'показано ' + shown.length;
}

document.getElementById('filters').append(...FILTERS.map(([k, t]) => {
  const b = h('button', {type: 'button', class: k === filter ? 'on' : ''}, t);
  b.addEventListener('click', () => {
    filter = k;
    for (const x of b.parentNode.querySelectorAll('button')) x.classList.toggle('on', x === b);
    draw();
  });
  return b;
}));
document.getElementById('q').addEventListener('input', ev => { query = ev.target.value; draw(); });

api('/api/' + C.kind).then(d => { entries = d; updateProgress(); draw(); })
  .catch(x => { list.replaceChildren(h('div', {class: 'empty'}, 'Не вдалося завантажити список: ' + x.message)); });
"""



def make_page(kind, title, intro, examples, chosen, use=True) -> str:
    conf = json.dumps({"kind": kind, "examples": examples, "chosen": chosen, "use": use},
                      ensure_ascii=False)
    return """<!doctype html><html lang="uk"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>""" + title + """</title><style>""" + CSS + """</style></head><body><main>
<header>
<div class="top"><h1>""" + title + """</h1><a href="/">← імена</a>
<span class="pill" id="prog">…</span></div>
<p class="muted" style="margin:6px 0 0">""" + intro + """</p>
<div class="bar"><i id="fill"></i></div>
<div class="tools"><span id="filters" style="display:contents"></span>
<input type="text" id="q" placeholder="Пошук" autocomplete="off">
<span class="muted" id="shown"></span></div>
</header>
<div id="list"><div class="empty">Завантаження…</div></div>
<script>const C = """ + conf + """;""" + JS + """</script></main></body></html>
"""


PAGE = make_page(
    "series", "Глосарій серій",
    "Спільні слова в назвах предметів (серії меблів, бренди, свята). Модель отримує їх як "
    "підказку: якщо в назві слово означає щось інше, вона перекладає за змістом.",
    "приклади", "українською (у кожній назві з цим словом)")

CRITTERS_PAGE = make_page(
    "critters", "Тварини",
    "Справжні українські назви комах, риб і морських тварин. Підтверджена тут назва (позначка "
    "«Переглянуто») обов’язкова скрізь: у назві, у «модель …» і в діалогах.",
    "що кажуть джерела", "українською (однина, як у грі)", use=False)

FIXES_PAGE = make_page(
    "fixes", "Забраковані назви",
    "Назви, які модель не змогла виправити за три раунди вичитки. Виправ назву (називний відмінок) "
    "або лиши як є, і постав «Переглянуто». Відмінки пораховуються самі.",
    "що не так (зауваження рецензента)", "українською (називний відмінок)", use=False)
