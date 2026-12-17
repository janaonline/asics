# Categories

One settings file per ASICS category. A city is assessed in each category: first choose the
city, then the category. There are two:

- **ULG** (Urban Local Government): its own set of questions. Each ULG question is answered
  once per city.
- **Parastatal**: each applicable question is answered separately for every parastatal in the
  city. The parastatals differ between cities; the question set and question codes are the same.

UPD, SC and DPG are **sections** inside a category's question bank. They are not categories.

Every category runs the same steps:

1. **Find sources**: the units to assess, their official websites, the Citation Sheet.
2. **Answer questions**: from the reviewed Citation Sheet only.
3. **Score**: from each Step 2 answer and its citation.

What differs is set here: the question bank, what is assessed (`unit`: `parastatal` or `ulg`),
which agent does each job in each step, the shared rules, where its city folders go, and its
scoring workbook (`scoring_code` names its files and sheets). See the main README, "Adding a
new ASICS category".

**`required_sources`** (`on` or `off`, default `off`; Parastatal sets `on`): when on, a score of 0
is allowed only if every source the question requires is in the agency's Citation Sheet and was
read. The table of required sources is `data/question_source_requirements.yaml`. With it off, a 0 is
judged as before.

**`crawl_max_pages`** (default 15 for Parastatal, 0 = off): Step 1 opens the menu links of each
agency's confirmed home page, one level deep. **`crawl_incomplete_on_dead_link`** (`strict` by
default, or `lenient`): strict makes any menu link that did not open an incomplete crawl; lenient
ignores a dead link whose text and address name no topic word. To switch, edit the word in the
category file, save, and restart the app.

**`link_decider`** (`rules` by default, or `off`): `rules` ranks the menu links by the link decision hook (Efficient Search Framework words; a generic word such as Policy or Contact counts only next to a specific word, a year or the agency's name). `off` restores the old ranking (topic words, then page order) exactly. Each crawled row's Notes ends with `crawl: menu, rank N, target X.`

**Deep site crawl** (`site_crawl`, off here; switch it on for one run with the Step 1 checkbox "Also crawl each confirmed website deeply" or `--deep-crawl`): after the menu pass the crawler follows child links and documents (PDF, Excel, Word), and the best pages (rules only, no model) become Citation Sheet rows labelled `crawl: site, depth N, rank N, target X.` The caps are settings: `site_crawl_pages` 150 and `site_crawl_minutes` 12 (shared with the menu pass), `site_crawl_promote_per_target` 5, `site_crawl_promote_per_agency` 40. Each added row costs one source-assessor call (about $0.03). Only a confirmed website is crawled. Scanned PDFs are never sent for model reading; the Site Pages sheet lists them as "needs human read", and its Promotion column says "cut by cap" with target, raw score and rank for an eligible page that did not fit.

**`staged_fetch`** (`on` or `off`, default `on`): a link the plain check cannot open is tried again
(its http/https and www forms), then in a headless Chromium browser (pages drawn by JavaScript;
a certificate that cannot be verified is bypassed only for the agency's own site and `.gov.in` /
`.nic.in`), then in the Wayback Machine (for a 404, a 5xx or a site that cannot be reached). The
Citation Sheet's last column, **Copy Type**, says how each copy was obtained (plain HTTP,
browser-rendered, certificate not verified, ARCHIVED <date>, stale archive, saved by team). An
archived copy can support a positive finding but never a zero, a required source or a complete
crawl; one older than **`archive_max_age_days`** (default 365) is not used. **`failure_cache_hours`**
(default 24): a link that failed every stage is not tried again for that long. **`fetch_time_cap_minutes`**
(default 20): after it, links in that run get the plain check only and Needs Attention lists them as
"not retried this run". `off` gives exactly the earlier plain check. **`fetch_cache_max_age_days`** (default 30):
a page opened in one city or step is reused from `outputs/_cache` for that long. **`scan_reading_budget_usd`**
(default 3.00; 5.00 for Parastatal): the most one run spends on Claude reading scanned PDFs, legal texts
and required sources first; a document that does not fit is skipped whole. **`scan_batch_wait_minutes`**
(default 20): how long Step 1 waits for a scan-reading batch before it finishes and collects it later.
Scan-reading copies carry their own marks: *read by Claude (scan)* (a PDF with no text layer),
*read by Claude (page images)* (a damaged file whose pages were rendered to pictures), *repaired* (a
damaged PDF the app rewrote and then read as text), *partial scan* (some pages did not come back; only
those are read again next time), *check transcription* (section numbers skip or repeat, so text may have
been dropped) and *scan reading in progress* (a batch Step 1 did not wait for). A partial scan, a
copy to check and one in progress, like an archived copy, cannot support a zero, a required source or a
complete crawl. PDFs up to 100 MB are downloaded in full.

**`scale_levels_to_max`** (default `off`; Parastatal: `DPG 4a, DPG 4b, DPG 4c, DPG 4d, DPG 4e`): a few questions list a score
level above their Max Score (DPG 4a to 4e list 5 / 2.5 / 0 but have a Max Score of 2). `off`: nothing is guessed; a score
above the Max Score is not written and the row is left for a person with the reason "scale mismatch" (a 0 is still
allowed when the zero rule allows it). `on`: every question's levels are scaled in proportion to its Max Score. A list of
codes: only those questions are scaled (5 to 2, 2.5 to 1, 0 to 0).

**`missing_required_source_policy`** (default `block`): `block` gives no zero when a required document is not in the
Citation Sheet (the score stays blank, "Missing: <document>"). `confirm` gives the zero with a CONFIRM note and
confidence at most Medium, unless the methodology names that document as the test; a required source that did not open
still blocks it. Run `scripts/policy_preview.py` to see what each setting does on the latest Step 2 answers.

**`answer_mode`** (default `strict`; Parastatal: `draft`): `strict` keeps every gate: a zero needs the required sources, a
clear scan and (for a website question) a complete crawl, otherwise the score stays blank. `draft` turns each gate into a
confidence reducer and a flag. The model always proposes its best-supported score or 0 and says what is missing; the code
works out the confidence (the model's own word can only lower it): **High** = sure (a positive score, a quote found, every
required source present), **Medium** = probably (a positive score with a gap, or a zero with no evidence where every
required document is present, the own-site search found nothing and the site crawl is complete), **Needs confirmation** =
please check (partial or doubtful evidence, or a zero whose support is incomplete). A zero is never High; an archived copy
or a partial scan never supports a High score or a Medium zero. A positive score still needs a quote that exists in a saved
copy. A blank stays only for "Left for a person", "Scale mismatch" and "No zero condition". Draft mode adds the columns
Review Priority and What I Checked and a Review Queue sheet to the Step 2 and Compare workbooks, and gives the model a
local search of the saved pages (LOCAL SEARCH) and, for a format question, a FORMAT FACTS line. To run strict once without
editing this file, set the environment variable `ASICS_ANSWER_MODE=strict`. The rules read only the requirement register
(`data/question_source_requirements.yaml`), these settings and the run's data, so a new city needs no code change.
