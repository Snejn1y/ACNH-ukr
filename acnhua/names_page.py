"""The review page of the name glossary: one HTML document with inline CSS and JS."""

CSS = """
:root{--bg:#f6f5f1;--card:#fff;--ink:#1d1d1b;--muted:#6b6a65;--line:#e4e2db;--accent:#2f7d4f;
--accent-soft:#dcefe2;--warn:#b5562a;--warn-soft:#f7e3d8;--run:#2a62b5;--run-soft:#dde7f7;
--field:#fbfaf7}
@media (prefers-color-scheme:dark){:root{--bg:#161614;--card:#21211e;--ink:#ecebe6;--muted:#a09e96;
--line:#33322e;--accent:#6cc28e;--accent-soft:#1f3a2a;--warn:#e98a5f;--warn-soft:#41271b;
--run:#7aa7ec;--run-soft:#1d2a40;--field:#1a1a18}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.45 system-ui,"Segoe UI",sans-serif}
main{max-width:1100px;margin:0 auto;padding:0 16px 48px}
header{position:sticky;top:0;z-index:5;background:var(--bg);padding:16px 0 10px;
border-bottom:1px solid var(--line)}
h1{font-size:22px;margin:0}
.top{display:flex;flex-wrap:wrap;gap:12px;align-items:center;justify-content:space-between}
.pill{padding:6px 12px;border-radius:999px;font-weight:600;background:var(--accent-soft);
color:var(--accent)}
.bar{height:8px;background:var(--line);border-radius:5px;overflow:hidden;margin:10px 0}
.bar i{display:block;height:100%;background:var(--accent);width:0}
.tools{display:flex;flex-wrap:wrap;gap:8px;align-items:center}
.tools button{border:1px solid var(--line);background:var(--card);color:var(--ink);
border-radius:999px;padding:6px 12px;font:inherit;cursor:pointer}
.tools button.on{background:var(--accent);border-color:var(--accent);color:var(--bg);font-weight:600}
.tools input{flex:1 1 180px;min-width:0}
input[type=text]{border:1px solid var(--line);background:var(--field);color:var(--ink);
border-radius:8px;padding:7px 9px;font:inherit;width:100%}
input[type=text]:focus{outline:2px solid var(--run);outline-offset:-1px}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px 16px;
margin-top:12px}
.card.done{border-left:5px solid var(--accent)}
.head{display:flex;flex-wrap:wrap;gap:4px 14px;align-items:baseline}
.head b{font-size:18px}
.muted{color:var(--muted)}
.cols{display:grid;grid-template-columns:minmax(260px,1fr) 1.4fr;gap:6px 24px;margin-top:10px}
.opt{display:flex;gap:8px;align-items:flex-start;margin:4px 0}
.opt input{margin-top:4px}
.opt small{display:block;color:var(--muted)}
.own{margin-top:8px}
label.k{display:block;font-size:12px;color:var(--muted);margin-bottom:2px}
.unit{margin-bottom:8px}
.unit .w{font-size:13px;color:var(--muted);margin-bottom:3px}
.cases{display:grid;grid-template-columns:repeat(4,1fr);gap:8px}
.flag{display:inline-block;background:var(--warn-soft);color:var(--warn);border-radius:6px;
padding:0 8px;margin:6px 6px 0 0;font-size:13px}
.foot{display:flex;flex-wrap:wrap;gap:10px 18px;align-items:center;margin-top:10px;
padding-top:10px;border-top:1px solid var(--line)}
.foot select{border:1px solid var(--line);background:var(--field);color:var(--ink);
border-radius:8px;padding:5px;font:inherit}
.foot button{border:1px solid var(--line);background:var(--card);color:var(--ink);
border-radius:8px;padding:6px 12px;font:inherit;cursor:pointer}
.foot button:disabled{opacity:.5;cursor:default}
.rev{font-weight:600;display:flex;gap:6px;align-items:center;cursor:pointer}
.st{font-size:13px;margin-left:auto}
.st.ok{color:var(--accent)}.st.err{color:var(--warn);font-weight:600}.st.busy{color:var(--run)}
.empty{padding:40px 0;text-align:center;color:var(--muted)}
@media (max-width:760px){.cols{grid-template-columns:1fr}.cases{grid-template-columns:1fr 1fr}}
"""

JS = r"""
const CASES = ['наз.', 'знах.', 'дав.', 'род.'];
const ATT = {
  ru_renamed: t => 'російський переклад дав персонажу інше ім’я' + (t ? ' (' + t + ')' : ''),
  forms_fallback: () => 'відмінки складені за правилами, модель їх не підтвердила',
  name_words: () => 'в імені менше слів, ніж потрібно для відмінків',
};
const FILTERS = [
  ['new', 'не переглянуті', e => !e.reviewed],
  ['pun', 'є жартівливий варіант', e => e.pun && e.pun !== '-'],
  ['att', 'потребують уваги', e => !!e.attention],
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

function attentionFlags(e) {
  return (e.attention || '').split('; ').filter(Boolean).map(a => {
    const i = a.indexOf(':'), code = i < 0 ? a : a.slice(0, i), tail = i < 0 ? '' : a.slice(i + 1).trim();
    return h('span', {class: 'flag'}, ATT[code] ? ATT[code](tail) : a);
  });
}

function updateProgress() {
  const n = entries.filter(e => e.reviewed).length;
  document.getElementById('prog').textContent = 'переглянуто ' + n + ' з ' + entries.length;
  document.getElementById('fill').style.width = (entries.length ? 100 * n / entries.length : 0) + '%';
}

function card(e) {
  let chain = Promise.resolve();
  const st = h('span', {class: 'st'});
  const say = (cls, text) => { st.className = 'st ' + cls; st.textContent = text; };
  const run = task => { chain = chain.then(task).catch(() => {}); return chain; };
  const root = h('div', {class: 'card'});
  const flags = h('div'), formsBox = h('div'), radios = h('div');
  const own = h('input', {type: 'text', value: e.chosen, spellcheck: false});
  const gender = h('select', {}, [['', 'рід не визначено'], ['m', 'чоловічий'], ['f', 'жіночий']]
    .map(([v, t]) => h('option', {value: v}, t)));
  const rev = h('input', {type: 'checkbox'});
  const regenBtn = h('button', {type: 'button'}, 'Перегенерувати відмінки');

  function formsFromInputs() {
    return [...formsBox.querySelectorAll('.unit')].map(u =>
      [...u.querySelectorAll('input')].map(i => i.value.trim()));
  }
  function mergeEntry(n) {
    Object.assign(e, n);
    root.classList.toggle('done', e.reviewed);
    rev.checked = e.reviewed;
    gender.value = e.gender;
    flags.replaceChildren(...attentionFlags(e));
    updateProgress();
  }
  function drawRadios() {
    const opt = (val, text, caption, src) => {
      const r = h('input', {type: 'radio', name: 'r' + e.key, disabled: !val});
      r.checked = !!val && e.chosen === val && e.source === src;
      r.addEventListener('change', () => pick(val, src));
      return h('label', {class: 'opt'}, r, h('span', {}, h('b', {}, text + ': '), val || '—',
        caption ? h('small', {}, caption) : null));
    };
    radios.replaceChildren(
      opt(e.base, 'за звучанням', '', 'base'),
      opt(e.pun === '-' ? '' : e.pun, 'жартівливий',
          e.pun === '' ? 'модель ще не дивилась на це ім’я'
            : e.pun === '-' ? 'модель не знайшла гри слів' : e.pun_reason, 'pun'));
  }
  function drawForms() {
    formsBox.replaceChildren(...e.forms.map((g, i) => {
      const word = e.words[i];
      if (!word) return h('div', {class: 'unit muted'}, 'У цьому імені немає слова для таблиці відмінків ' + (i + 1) + '.');
      return h('div', {class: 'unit'}, h('div', {class: 'w'}, 'Відмінки слова «' + word + '»'),
        h('div', {class: 'cases'}, CASES.map((c, k) => {
          const inp = h('input', {type: 'text', value: g[k] || '', spellcheck: false});
          inp.addEventListener('change', () => saveForms());
          return h('div', {}, h('label', {class: 'k'}, c), inp);
        })));
    }));
  }
  function redraw() { own.value = e.chosen; drawRadios(); drawForms(); }

  async function save(body, okText) {
    say('busy', 'зберігаю…');
    try {
      mergeEntry(await api('/api/names/' + encodeURIComponent(e.key), body));
      say('ok', okText || 'збережено');
      return true;
    } catch (x) { say('err', x.message); return false; }
  }
  async function saveForms() {
    await run(() => save({forms: formsFromInputs()}));
  }
  async function regenAndSave(name, source) {
    say('busy', 'генерую відмінки…'); regenBtn.disabled = true;
    let r = null;
    try {
      r = await api('/api/names/' + encodeURIComponent(e.key) + '/regen',
                    {chosen: name, gender: gender.value});
    } catch (x) { say('err', x.message + ' Ім’я збережу з відмінками за правилами.'); }
    regenBtn.disabled = false;
    const body = {chosen: name};
    if (source) body.source = source;
    if (r) { body.forms = r.forms; body.forms_by = r.forms_by; body.attention = r.forms_attention; }
    if (await save(body, r ? 'збережено разом з відмінками' : 'збережено, відмінки за правилами'))
      redraw();
  }
  function pick(name, source) { return run(() => regenAndSave(name, source)); }

  own.addEventListener('change', () => {
    const name = own.value.trim();
    if (name === e.chosen) return;
    pick(name, 'owner');
  });
  regenBtn.addEventListener('click', () => run(() => regenAndSave(e.chosen, null)));
  rev.addEventListener('change', () => run(() => save({reviewed: rev.checked})));
  gender.addEventListener('change', () => run(() => save({gender: gender.value})));

  root.append(
    h('div', {class: 'head'}, h('b', {}, e.en), h('span', {class: 'muted'}, 'у російській: ' + e.ru_visible)),
    flags,
    h('div', {class: 'cols'},
      h('div', {}, radios, h('div', {class: 'own'}, h('label', {class: 'k'}, 'або своя назва'), own)),
      formsBox),
    h('div', {class: 'foot'},
      h('label', {class: 'rev'}, rev, 'Переглянуто'), gender, regenBtn, st));
  mergeEntry({});
  redraw();
  return root;
}

function draw() {
  const f = FILTERS.find(x => x[0] === filter)[2], q = query.trim().toLowerCase();
  const shown = entries.filter(e => f(e) && (!q ||
    [e.en, e.ru_visible, e.chosen, e.base, e.pun].some(s => (s || '').toLowerCase().includes(q))));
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

api('/api/names').then(d => { entries = d; updateProgress(); draw(); })
  .catch(x => { list.replaceChildren(h('div', {class: 'empty'}, 'Не вдалося завантажити імена: ' + x.message)); });
"""

PAGE = """<!doctype html><html lang="uk"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Глосарій імен</title><style>""" + CSS + """</style></head><body><main>
<header>
<div class="top"><h1>Глосарій імен</h1><a href="/series">серії предметів →</a> <a href="/critters">тварини →</a> <a href="/fixes">забраковані →</a>
<span class="pill" id="prog">…</span></div>
<div class="bar"><i id="fill"></i></div>
<div class="tools"><span id="filters" style="display:contents"></span>
<input type="text" id="q" placeholder="Пошук за іменем" autocomplete="off">
<span class="muted" id="shown"></span></div>
</header>
<div id="list"><div class="empty">Завантаження…</div></div>
<script>""" + JS + """</script></main></body></html>
"""
