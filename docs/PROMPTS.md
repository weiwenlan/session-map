# The prompts (engine/prompts.py)

The prompts are written in Chinese, because the engine was first built and tuned for Chinese conversations. They are not translated, so behaviour stays the same as what was tested. This page explains what each prompt does and how the page ends up in the conversation's language.

## How a page is built

```text
events.jsonl ─ pack.py: turns, who spoke, form answers, links and files with short ids (L1, F1 …)
   ├─ extract (3 parallel calls)  ASKS_TASK · STATE_TASK+CORE_RULES · STATE_TASK+THINGS_RULES
   ├─ program checks the ledger   every quote must be found word for word in its turn, or the item is dropped
   ├─ audit (3 parallel calls)    ASKS_AUDIT_TASK · STATE_AUDIT_TASK (+CORE_SPECIAL / THINGS_SPECIAL)
   ├─ targeted fixes              FIX_LEDGER_TASK (only the items the checks flagged)
   ├─ same-task merge             TODO_MERGE_TASK (one to-do written in three places becomes one)
   ├─ write the page              WRITE_TASK (+RULES, SCHEMA, BLOCKS_NOTE) · FIG_TASK (data charts)
   ├─ completeness check ×2       AUDIT_TASK → REVISE_TASK
   ├─ row fixes ≤2 passes         FIX_TASK (only rows with problems the program found)
   └─ conversation map            FLOW_TASK (+FLOW_RULES, FLOW_JSON) → program checks → FLOW_FIX_TASK if needed
later turns: UPDATE_TASK (ledger) → TODO_MERGE_TASK → PATCH_TASK (page) → FLOW_UPDATE_TASK (map) → FIX_TASK
```

Each call is one non-interactive Copilot CLI run with no tools (see `engine/llm.py`), and must return one JSON object. The program does not trust the output: it checks quotes against the conversation, lengths, references between items, duplicates and internal code names, and sends back only the items that failed.

## What each prompt does

| Prompt | Used for | Output |
|---|---|---|
| `PREFIX`, `QUOTE_RULE` | Shared opening: the conversation and its numbered materials, and the rule that every quote is copied word for word (6–40 characters) from its turn. | — |
| `ASKS_TASK` | Every question the user actually asked: the answer they got, the facts behind it, and which facts were later superseded. | `asks` ledger |
| `STATE_TASK` + `CORE_RULES` / `CORE_JSON` | User-level decisions (with why, and what was given up), open questions for the user, and the numbers that drove decisions (with their scope). | `decisions`, `pending`, `numbers` |
| `STATE_TASK` + `THINGS_RULES` / `THINGS_JSON` | Outputs you can open or run, dated to-dos, checklists with status, and things still running in the background. | `outputs`, `dated`, `checklists`, `runs` |
| `ASKS_AUDIT_TASK`, `STATE_AUDIT_TASK`, `CORE_SPECIAL`, `THINGS_SPECIAL` | A second reading of the same conversation against the first ledger. It looks for what was missed, what was superseded later, and what is stale. | changes only |
| `FIX_LEDGER_TASK` | Repairs only the ledger items the program flagged, such as a missing scope, an internal code name, or a restated request counted as a decision. | changed items |
| `TODO_MERGE_TASK` | Finds to-dos that are the same task written differently, even in two languages, so each task appears once. | groups |
| `WRITE_TASK`, `RULES`, `SCHEMA`, `BLOCKS_NOTE` | Writes the page from the checked ledger: title, lede, "now", key numbers, entry points, grouping and question rows. Blocks the program lays out itself are not rewritten. | page JSON |
| `FIG_TASK` | 0–3 data charts: a timeline, a side-by-side table or bars. A chart is drawn only when the data has a relationship worth showing. | chart specs |
| `AUDIT_TASK`, `REVISE_TASK` | Checks the page against the ledger for gaps and repeats, then rewrites; this runs twice. | page JSON |
| `FIX_TASK` | Fixes only the rows the program flagged, such as text over length or a fact written twice. | changed rows |
| `FLOW_TASK`, `FLOW_RULES`, `FLOW_JSON` | The conversation map: topics side by side, lines that branch from the step they grew out of, the user's steps, and the options the AI offered at each step (taken or not). | map JSON |
| `FLOW_FIX_TASK` | Repairs only what the map check flagged: a missing step, a "staircase" of lines, an unquotable option, a label too long. | changed map |
| `UPDATE_TASK`, `PATCH_TASK`, `FLOW_UPDATE_TASK` | Incremental update after new turns: only the changes to the ledger, the page and the map. | changes only |

## Language

- **The language is chosen by the program before any call** (`core.lang_for`):
  1. a `lang=` option in the switch file;
  2. the `language` setting;
  3. the language this page was first built in;
  4. otherwise, detection on the user's own messages: Chinese characters ≥ Latin words → Chinese, anything else → English.
- **English directive.** For English conversations, `llm.call_json` wraps every prompt with an English output directive (`EN_HEAD` / `EN_TAIL` in `engine/llm.py`). It says:
  - write all reader-visible text in natural English;
  - keep quotes verbatim;
  - keep JSON keys and the fixed category codes (such as 拍板 / 答复 / 确认 / 去办) unchanged, because they are codes, not text;
  - read length limits as display width: a Chinese character counts 1, anything else 0.55.
- **The page's fixed text** comes from the I18N table in `engine/template.html`, which also turns those category codes into labels. Text the program adds itself comes from `engine/i18n.py`.
- **Leak check.** On an English page, a lint marks any Chinese characters or Chinese punctuation left in reader-visible fields; quotes, paths, URLs and code are exempt. Those rows go back to the fix pass.
- **Tests.** In testing, three English conversations produced pages with no Chinese at all.

## Examples inside the prompts

The prompts illustrate their rules with short made-up examples, such as a trip budget, a photo backup or a cache cleanup. They are not taken from any real conversation.
