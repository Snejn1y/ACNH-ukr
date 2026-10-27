# Group-50 grammar tags (EUru)

Source: scan of all 120 498 EUru messages (all 11 archives). Markup as produced by
`acnhua.formats.msbt.raw_to_markup`. Variant params = `head` + repeated
(`u16` byte length + UTF-16LE string). Head length is **fixed per type** (see
`acnhua.tags.HEAD_LEN`); it is not brute-forced, because a 50.9 head `0000`
would also parse as an empty first variant.

## Variant tags (masked as full word forms `{n:FORM1|FORM2|…}`; the model rewrites the forms)

| Tag | Count | Head | Variants | `VARIANT_LABELS` | Meaning / evidence |
|---|---|---|---|---|---|
| 50.6 | 12 758 | 0 B | 2 | `чол\|жін` | Player's gender. Mostly no name substitution nearby; `Я передумал{\|а}`, `Дорог{ому\|ой} друг`. |
| 50.5 | 1 474 | 0 B | 2 | `чол\|жін` | Gender of the person in `{115.0}` (co-occurs with 115.0): `он{\|а} еще нигде не проживает`, `{Ему\|Ей}`. |
| 50.7 | 953 | 0 B | 2 | `чол\|жін` | Gender of the person in `{115.1}`: `{115.1} даже подарил{\|а}`, `{его\|ее}`. |
| 50.22 | 11 646 | 0 B | 4 | `наз\|знах\|дав\|род` | Case table of the item name it is part of: `стен{а\|у\|е\|ы}`, `мегафон{\|\|у\|а}` (3rd = dative, not prepositional), animate `Риз и Сайрус{\|а\|у\|а}`. |
| 50.17 | 2 256 | 4 B | 3 | `ч\|ж\|с` | Agreement with the gender of a referenced name: `заводн{ой\|ая\|ое}`, `Учитель{\|ница\|}`. Head as in 50.24 (`000000cd` = the item name in the same string). |
| 50.24 | 3 964 | 4 B | 4 | `ч\|ж\|с\|мн` | Agreement with gender/number of a substitution: `котор{ый\|ую\|ое\|ые}`, `н{его\|ее\|его\|их}`. Head byte 0 points to the substitution (`0e`→115.0, `0f`→115.1, `12`→125.0, `14`..`1b`→125.2..125.9, `1e`..→135.x, `05`→110.15); byte 1 = sub-index. For people (115.x) slots 3–4 are usually empty. |
| 50.9 | 256 | 2 B | 3 | `1\|2-4\|5+` | Plural form for a number: `час{\|а\|ов}`, `игрок{\|а\|ов}`, `{набор\|набора\|наборов}`. Head = which number argument (`0000`, `0001`, …, `0400`). |

All 33 307 variant tags in the corpus decode and re-encode byte-for-byte
(`tests/test_tags.py::test_encode_decode_roundtrip_all_ru`). Variants may contain
Cyrillic, space and ASCII punctuation (`ой-то`, `ла?`, `ется `); a tag whose variants
contain `{ } [ ] |` or that fails to round-trip would get `decode_variants() is None`
and be masked as plain `[[n]]` (none occur in the current corpus).

## Non-variant group-50 tags (masked as `[[n]]`, copied unchanged)

| Tag | Count | Params | Meaning |
|---|---|---|---|
| 50.0 | 9 527 | `XX0000cd` | Gender/number class of the item name that follows: `01` m, `02` f, `03` n, `05` plural (`000103cd` before Latin brand names). |
| 50.23 | 4 792 | `NNcd` | Inflect the following substitution in case NN: `00` nom, `01` acc (`Заказать …`), `02` dat (`отправлен …`, `к …`), `03` gen (`насчет …`). Same order as 50.22. |
| 50.3 | 19 230 | — | Before a name substitution (likely capitalisation/form). |
| 50.2 / 50.4 / 50.29 | 9 / 3 / 1 | — | Rare, before substitutions / symbols. |
| 50.18 / 50.21 / 50.28 / 50.31 | 11 / 6 / 1 / 1 | `00cd` | After number tags `{90.x}`. |

Ukrainian note (masking, `acnhua.tags.mask`/`unmask`): the model never sees bare endings.
`mask` moves the RU word stem right before a variant tag (the maximal run of letters,
apostrophes and inner hyphens; empty after a space, a line break or another tag) into
every variant, so `Я смастерил{50.6:…}!` is shown as `Я {0:смастерил|смастерила}!`.
The model writes complete Ukrainian words (`Я {0:змайстрував|змайструвала}!`); `unmask`
puts their longest common prefix (`змайструва`) as plain text before the tag and encodes
the remainders (`в|ла`) with the RU head. Forms identical to RU keep RU's own split, so
masking round-trips every RU line byte-for-byte; such a translation gets the soft flag
`variants_same_as_ru` (RU word copied, or a name like `Сайрус` that is the same in both).
The form count must equal RU; a form may be empty only where the RU full form is empty.
Forms are trimmed words (edge spaces only where RU's form has them), and no letter may be
glued directly before `{n:` (that would double the stem, e.g. `змайстру{n:змайстрував|…}`).
Limitation: a variant tag directly after another tag has an empty stem, so it is still shown
as bare endings when RU's variants are endings (e.g. `[[0]]{1:|по}`, `{1:|а}`); 52 distinct RU
texts have such a slot (many are already whole words such as `{n:пень|пень|пню|пня}`).
