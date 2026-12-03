# Audit of the answer-sheet columns (Master Fix List item 10)

Read-only audit. **Nothing was removed or renamed**; every recommendation below is a proposal for the programme
team to decide. Written 1 Dec 2026 against the code as it is on the branch `rename-vertical-to-category`.

"Reads" means code that reads the column back from the saved workbook (not code that writes it). "Decides" means
the value changes what the app does next (a score, a gate, a check), as opposed to being shown to a person.

## 1. Step 2 answers workbook (`<city>_..._Answers.xlsx`)

Written by `workbook.write_workbook` (`src/asics_agent/workbook.py`). Sheets: **How to Review** (guide),
**Needs Attention** (team-audience issues), **Technical Log** (developer issues), and the scoring sheet
**`<City> Parastatal`** (one row per agency and question). The scoring sheet's columns are `SCORING_COLUMNS`
(workbook.py); a re-run keeps a person's Reviewer Decision and Reviewer Comments (never written by the app).

| Column | Written by | Read back by (file: function) | Shown where | Decides? | Recommendation |
|---|---|---|---|---|---|
| Parastatal | `write_workbook` (name) | `compare.read_step2`, `phase2.load_evidence`, `eval_report.step2_table`, `policy_preview.preview`, `city_view_page` | everywhere | Yes (row key) | **Keep** |
| Question ID | `write_workbook` (raw id) | same as above | everywhere | Yes (row key) | **Keep** |
| Question | `write_workbook` (bank text) | `phase2.load_evidence` -> `ai.check_step2` (does Step 2 answer the same question as the template), `compare.read_step2` | city view detail | Yes (question-changed check) | **Keep** |
| Status | `Answer.status` | `phase2.load_evidence` (Step 3 skips "Insufficient Evidence"), `compare`, `city_view_page` filter | city view, filters | Yes | **Keep** |
| Answer | `Answer.answer` | `phase2.load_evidence` (Step 3 prompt) | city view detail | Yes (Step 3 input) | **Keep** |
| Proposed Score | `Answer.proposed_score` | `compare.read_step2` (AI score of last resort), `eval_report`, `policy_preview`, `city_view_page` | city view ("score / max") | Yes | **Keep** |
| Blank Reason (new) | `Answer.blank_reason` (`reason_codes.step2_reason`) | `compare.read_step2` (Compare workbook's Needs Attention sheet) | next to Proposed Score | Counts only | **Keep** |
| Max Score | `Question.max_score` | `city_view_page` (display "score / max") | city view | No | **Keep** (cheap, reviewers need it beside the score) |
| Class | `Answer.answer_class` | `phase2.load_evidence` (Step 3 prompt), `compare.read_step2` | city view | Informs Step 3 (R = held, not published) | **Merge** with Confidence into one "Class / Confidence" cell, or hide |
| Confidence | `Answer.confidence` | `phase2.load_evidence`, `compare.read_step2` | city view | Informs Step 3 | **Merge** (see Class) |
| Review Priority | `Answer.review_priority` | `phase2.load_evidence`, `review_queue.from_answers` | Review Queue sheet | Draft mode only: 1 = check first, blank = no review needed | Keep (draft mode) |
| What I Checked | `Answer.what_i_checked` | `phase2.load_evidence` (Step 3 comment) | Review Queue sheet | Draft mode only: sources read, index searches, crawl state, missing or archived documents | Keep (draft mode) |
| Rubric Band | `Answer.rubric_band` | `compare.read_step2` (shown as "AI rubric band (Step 2)") | Compare sheet only | No | **Hide** (details block) |
| Citation ID | `Answer.citation_id` | `phase2.load_evidence`, `compare.read_step2`, `final_qa.qa_answers` (S3-06) | city view | Yes (Step 3 reads this row first) | **Keep** |
| Citation | title + section | none | none | No | **Merge** into Citation ID / Link ("CIT-3 Karnataka Act, s.12") |
| Citation URL | `Answer.citation_url` | `compare.read_step2`, `recheck.py` (re-opens the link), `city_view_page` | city view | Yes (re-check) | **Keep** |
| Where to Find It | `Answer.where_to_find` | `compare.read_step2`, `city_view_page` | city view | No | **Merge** with Search Phrase into "Where to look" |
| Search Phrase | `Answer.search_phrase` | `city_view_page` only | city view | No | **Merge** (see above) |
| Evidence Excerpt | `Answer.evidence_excerpt` | `phase2.load_evidence` (Step 3 prompt), `recheck.py` (quote still on the page), `city_view_page` | city view | Yes | **Keep** |
| Saved Copy | `workbook._saved_copy` (a link to the snapshot) | none | none (a link in the cell) | No | **Hide** (details block); it is also in the Citation Sheet |
| Notes | `Answer.notes` | `phase2.load_evidence` (reads ZERO-CHECKED), `compare` (reads `Missing:`, ZERO-CHECKED, `ALSO:`), `policy_preview` (held rows), `final_qa` (S3-06) | city view | **Yes, machine-read** | **Keep, but clean** (proposal 3a) |
| Source Needed | `Answer.missing_evidence` | `phase2.load_evidence` (StepTwoAnswer.source_needed), `city_view_page` | city view | No (shown to the person) | **Keep** |
| Team Context Used | `Answer.memory_used` | `city_view_page` only | city view | No | **Hide** (details block) |
| Reviewer Decision | a person (dropdown Agree / Disagree / Needs change) | `city_view_page` (display) | city view | **Nothing consumes it** | **Keep**, and start using it (proposal 3b) |
| Reviewer Comments | a person | `city_view_page` (display) | city view | **Nothing consumes it** | **Keep**, and use as a source of candidate rulings (proposal 3b) |
| Parastatal Type | `Parastatal.type` | `compare.read_step2` (`unit_type`) | Compare sheet | No | **Hide** |
| Pillar | `Question.pillar_name` | none | none | No | **Remove** (copy of the Question Bank sheet) |
| Tag | `Question.tag` | none | none | No | **Remove** (copy of the bank) |
| Assessment Level | `Question.assessment_level` | none | none | No | **Remove** (copy of the bank) |
| Source Used | `Answer.source_used` ("Citation Sheet" / "Sub-indicators" / "None") | none | none | No | **Remove** (derivable: Citation ID blank = None) |

Totals: 28 columns. **Dead (written, never read back): 6** (Citation, Saved Copy, Pillar, Tag, Assessment Level,
Source Used). **Display only: 8** (Max Score, Rubric Band, Where to Find It, Search Phrase, Team Context Used,
Reviewer Decision, Reviewer Comments, Parastatal Type). **Duplicates:** Class, Confidence and Rubric Band repeat the
`CLASS:` line the model writes at the start of Notes; Notes also repeats the citation, the team context and the
source needed; Where to Find It and Search Phrase both derive from the quote; Citation ID, Citation and Citation URL
describe one source. **Machine-read, so risky to change:** Notes, Status, Citation ID, Question ID, Parastatal,
Answer, Evidence Excerpt, Citation URL, Class, Confidence, Proposed Score, Source Needed.

### Other sheets

* **How to Review** (guide): text only, read by nobody. Keep; update when the layout changes.
* **Needs Attention**: columns Priority, About, What we found and what to do. Written by `_write_issue_sheets`;
  read by people only. It now also carries one line per blank-score reason with its count, and one "Final check"
  line per blank row that has no reason.
* **Technical Log**: Severity, Phase, Ref, Audience, Message. Developer audience; nothing reads it back.
  **Hide** in the reviewer copy (keep the sheet).

### Proposed simpler reviewer layout (no implementation)

Visible: Parastatal, Question ID, Question, Status, Proposed Score, Blank Reason, Max Score, Answer, Citation ID,
Link (the Citation URL), Quote (the Evidence Excerpt), Where to look (Where to Find It and Search Phrase merged),
Notes (cleaned of machine markers), Reviewer Decision, Reviewer Comments. A hidden **Details** block (grouped
columns) keeps Class/Confidence (merged), Rubric Band, Source Needed, Team Context Used, Saved Copy and Parastatal
Type. Remove Pillar, Tag, Assessment Level, Source Used and the separate Citation column. Because every reader
finds columns by header (`workbook.canonical_header`), hiding and merging are safe for the readers above except
that Class, Confidence, Notes and Source Needed are read by name and must stay (merged cells must keep their
names, or `phase2.load_evidence` and `compare.read_step2` need a small change).

## 2. Step 3 AI workbook

**Parastatal category (`PARASTATAL_<code>_AI.xlsx`, one per section UPD / SC / DPG):** a copy of the team's
template (`scoring/template_fill.py`, `scoring/template_scoring.py`). The app adds no column and no sheet; it writes
into cells the template already has, found by header (`scoring/template_import.ALIASES`):

| Template column | Written by | Read back by | Decides? | Recommendation |
|---|---|---|---|---|
| Score / Points (formula or typed) | the template's formulas, or `template_scoring._typed_score` | `compare.step3_from_templates`, `eval_report`, `scores.py` | Yes | Keep |
| Input columns (per question) | `template_scoring` (`values`) | `compare` (inputs in common) | Yes (the formula's inputs) | Keep |
| Source Link or Evidence Document | `found["source_link"]` | `compare` ("AI link (Step 3)") | No | Keep |
| Chapter / Provision / Clause / Page | `found[...]`, `locate_quote` | `compare` (shown) | No | Keep (people fill them too) |
| Latest Information (FY or Year or Date) | `found["latest_information"]` | none | No | Keep (the team's field) |
| Scorer Comments (Why the score was given) | `comments` list: methodology band, AI comment, `Quote: "..."`, notes, and now `[Reason: ...]` on a last line | `compare` parses the quote and the confidence with a regex (`_QUOTE`, `_CONFIDENCE`); `reason_codes.parse_tag` | **Yes, machine-read** | Keep; same format, reason on its own last line |
| Additional Comments | "Scored by AI \| Citation <id>: <title> \| Step 2 class ... \| model ... \| run ..." | `compare` parses `Citation <id>:` (`_CITATION`) | **Yes, machine-read** | Keep |
| Scorer | not written (people's column) | `compare` | No | Keep |

The team's templates have no room for a Blank Reason column, which is why the reason sits on the last line of
Scorer Comments and in the run's JSONL log (`reason_code`), and why the counts go to the Scores page ("Needs a
look") and the Compare workbook's **Needs Attention** sheet.

**Older review sheet (`Scores (start here)`, ULG category only, `scoring/ai.py` `REVIEW_COLUMNS`):** Question, Row,
Question text, Max score, Your score, Your comments, Status, Step 2 status, Step 2 answer, Citation, Link, Quote,
AI's reasoning, Why left for a person (+ AI score, Agrees with AI?, Final score on the review sheet). Read back by
`compare.read_step3` (AI score, Your score, Link, Status, Question text) and `scoring_page._ai_summary`. Keep; "Step
2 answer" and "AI's reasoning" are long text columns people rarely read: **hide** them by default.

## 3. Proposals (not implemented)

### 3a. Move the machine markers out of free-text Notes into hidden fields

Today four markers live inside the Notes text and several files read them by regex, which is fragile (a wording
change breaks a reader silently):

| Marker | Written in | Read in |
|---|---|---|
| `ZERO-CHECKED: ...` | `agents/sections/base.py` `finalize` (`source_requirements.ZERO_CHECKED`) | `scoring/ai.py` `zero_gate`, `scoring/compare.py` `_zero_route` |
| `Missing: <document>.` | `source_requirements.decide_zero` (`ZeroDecision.note`) | `scoring/compare.py` (candidate zero), `scripts/policy_preview.py` (`HELD`) |
| `ALSO: CIT-..` / `Other sources used:` | the model's notes, rewritten in `base.finalize` | `agents/final_qa.py` `citations_used`, `scoring/compare.py` (`_OTHER_IDS`), `base.finalize` |
| `CLASS: ..; CONFIDENCE: ..; BAND: ..` | the model's notes | `base.parse_class_line` (turned into Class, Confidence, Rubric Band) |

Proposal: dedicated fields on `Answer` (`zero_checked: bool`, `zero_missing: str`, `other_citations: list[str]`),
written to a hidden "Details" block of the answers sheet (and, for the template-based Step 3, to the JSONL log and
the `.ai_info.json` sidecar, since the team's templates cannot take columns). Files and functions that would change:
`models.py` (`Answer`), `agents/sections/base.py` (`finalize`, `parse_class_line`), `source_requirements.py`
(`decide_zero`), `workbook.py` (`SCORING_COLUMNS`, `write_workbook`), `scoring/phase2.py` (`load_evidence`,
`StepTwoAnswer`), `scoring/ai.py` (`zero_gate`), `scoring/compare.py` (`read_step2`, `_zero_route`,
candidate-zero code), `agents/final_qa.py` (`citations_used`), `scripts/policy_preview.py`. Old workbooks would keep
working if each reader falls back to the Notes text when the field is absent. Risk: medium (touches the Step 2 to
Step 3 hand-off); benefit: Notes become plain reading text and the readers stop depending on wording.

### 3b. Reviewer Decision and Reviewer Comments feed the golden set and the rulings

Nothing reads these two columns today. Proposal: **Reviewer Decision = Agree** is the approval marker for the golden
set (a row a reviewer agrees with, with its AI answer, joins `data/eval_set.yaml`'s companion "approved answers",
so the eval can measure on approved rows and not only on people's scores); **Disagree** and **Needs change** rows go
to the review list. **Reviewer Comments** are the source of *candidate rulings*: a comment on a Disagree row ("a
Bill is not the law in force; use the Act") is collected into a draft rulings file for the programme team to approve
at the joint session. This is also what the reason "Pending ruling" is reserved for.

## 4. Blank Score Reason codes (items S3-03, S2-09)

Eight fixed reasons, in `src/asics_agent/reason_codes.py`. A blank score always carries one; a blank without one is
listed as **Final check (no reason given)** and a person looks at it.

**"Pending ruling" is reserved.** It is for the rulings file the programme team builds after the joint session.
Nothing in the code uses it yet. A placeholder methodology, a missing Max Score, a source that is a Bill or a draft
or is dated after the cut-off all map to **Left for a person** until that file exists.

| Reason | Step 2 causes (`reason_codes.step2_reason`) | Step 3 causes (`reason_codes.CODE_FOR_KIND`) |
|---|---|---|
| Search incomplete | a zero held back because a required document is missing from the Citation Sheet (`zero_state = missing`) | `zero_gate` (document missing), `years` (fewer years of figures than the template needs) |
| Key source inaccessible | `source_hold`, a required source that did not open or was only partly read (`unreadable`, `blocked_by_scan`) | `citation_changed`, `zero_gate` whose note says the source did not open |
| Pending ruling | (reserved, not used) | (reserved, not used) |
| Left for a person | placeholder methodology or no Max Score (`NO RULE`), a Bill/draft/cut-off fetch pending (`PENDING FETCH`), quote not found or other failed check (`Human Verification Required`), roll-ups the methodology does not sum or whose components have no score | `no_answer`, `mismatch`, `check_failed`, `cutoff`, `off_level`, `template_problem`, `failed`, `no_max`, `benchmark` |
| Scale mismatch | the methodology's levels are above the Max Score and the question is not on the scale list (`scale_levels_to_max`) | `scale_mismatch` |
| Not in the Citation Sheet | Insufficient Evidence: no Citation Sheet source supports an answer | `no_evidence` |
| In the sheet but does not decide the answer | Partially Answered, or Answered with no score | `undecided` |
| Not published by the government | answer class **R** (held, not proactively published: an RTI target) | (none yet: Step 3 reads Step 2's class only as context) |

## 5. Consistency checks added (S3-04, S3-06)

In `agents/final_qa.qa_answers` (Step 2) and `scoring/template_scoring.consistency_problems` (Step 3):
an Answered row that names a band but has no score and no reason; Insufficient Evidence or Not Applicable with a
score; a score below 0 or above the Max Score (+ 0.02); every citation an answer uses (its Citation ID and the ids
after `ALSO:` / `Other sources used:`) must exist in the Citation Sheet. All sums and comparisons use one tolerance,
`scoring/tolerance.SUM_TOLERANCE = 0.02`, so DPG 7's 9.99 counts as 10.
