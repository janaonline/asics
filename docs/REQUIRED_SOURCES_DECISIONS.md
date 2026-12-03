# Required sources: decisions for the programme team

The table `data/question_source_requirements.yaml` says which documents a question needs before the AI may give a score of 0. It is a **draft**: it works with the defaults below even if nobody answers. Where I was unsure, I made the row ask for more, so the worst case is a blank score, not a wrong 0.

Each question has a recommended default. Answer "Yes" or "No" (or write a change). Counts come from a free test on the current Bengaluru and Bhubaneswar Citation Sheets, using the 125 rows where people gave 0 and the AI left the score blank. They show the effect of the default, not whether a 0 is right.

Tags such as [ACT] or [RULES] are the first word of "What This Source Is Useful For" in the Citation Sheet. If the team edits a row, keep its tag.

| # | Question | Default | Effect of the default |
|---|---|---|---|
| 1 | Where a question says "check the Act **and rules**", must the Citation Sheet hold a [RULES] row before a 0 is allowed? | **Yes** | 19 of the 125 rows lack a Rules row. Answering No takes 10 rows out of "missing", but only 1 more becomes a 0: the rest are blocked by the scan or have a source that did not open. |
| 2 | For a "is it on the website?" question (DPG 5a to 5h, DPG 6, DPG 7b, 7c, DPG 8b, SC 4b, 5b, 6b, 7b, 8b), a 0 needs a **complete site crawl**: Step 1 opens every menu link on the agency's confirmed home page (same site, at most 15 pages) and every one must be captured. An incomplete crawl, a JavaScript menu, or no crawl keeps the score blank ("Missing: complete site crawl"). Decided with the programme team; shown here so the effect is visible. | **Yes** | Until a crawl has run, no website question can be a 0. In the free test, 64 of the 125 rows lack a complete crawl. |
| 3 | Before a 0 for "no provision / not found", a code scan reads the **whole** text of each required document. If any passage has the question's key words, the 0 is blocked and the passage is shown to the model. Should the scan lean towards blocking (a passage with a topic word and a related word is enough)? | **Yes** | Blocks 22 of the 32 rows that have every required source. Many hits are real (for example the BWSSB site shows an "Annual report" link). Answering No means loosening the word lists, which I would then tune with you. |
| 4 | DPG 3 says "0 if no official website is found". The Citation Sheet cannot prove that no website exists. May the gate allow a 0 here? | **No** (stays blank, and a person decides) | No row is affected today. |
| 5 | An agency with **no parent Act** (WATCO, CRUT, BMRCL, K-RIDE): is the required document its **constitution document** (MoA/AoA, incorporation order or board resolution), and does a general Companies Act or Societies Registration Act **not** count as its Act? | **Yes** | 25 of the 125 rows are blank because no constitution document is in the sheet. Step 1 will now look for one ([CONSTITUTION]). |
| 6 | The code decides "has a parent Act or not" from the **Governing Act** text in the Sources workbook (blank, "No parent Act located", "Not established", "Not verified" or a general law means no parent Act). The register itself holds nothing for this. May the team correct a wrong result by adding a line `legal_base_overrides: {WATCO: constitution}` to the table? | **Yes** | Applies to the 11 agencies in Bengaluru and Bhubaneswar. 10 of 11 read as expected. OWSSB (not ticked for the run) has a blank text, so it reads as "no parent Act" until the team fills it in. |
| 7 | Eight questions have an **empty Evidence cell** in the bank (DPG 4, 5f, 7b, 7c, SC 6a, 6b, 7a, 7b). Should I use the "Check ..." sentence alone for them? (DPG 4 has no rule at all, so it never allows a 0.) The team should still fill the cells in the bank. | **Yes** | DPG 5f, 7b, 7c, SC 6a, 6b, 7a, 7b are marked "needs a decision" in the table. |
| 8 | DPG 4 (a placeholder note), DPG 7a and SC 12b state **no zero condition**. Should the gate never allow a 0 for them? DPG 7a also contradicts itself (1.11 marks per part but "1.25" and "3.33" in the text), so please check the wording. | **Yes** | They stay as today. |
| 9 | DPG 5a to 5h, Part A: "or the latest available ... is **older than the permitted period**". What is the period? | **The same sentence's own limit** (the current year or the two years before it), and only a dated document can show "too old", so this is never an absence 0 | No row is affected. Please confirm, and say if other document types (for example the annual report) have a different period. |
| 10 | Law/Policy questions use the Act "as amended". Must an [AMEND] row be in the sheet, as well as the Act? | **No.** The [ACT] row must give the version and date, and the 31 Aug 2026 cut-off still applies | Fewer blank rows. Answering Yes makes it stricter. |
| 11 | UPD 1b and DPG 8b say evidence "**may include**" a list (plans, minutes, resolutions, website...). Must every item be in the sheet? | **No.** A plan document and the website are required, not the whole list | The other items cannot all be public. |
| 12 | SC 1 says "check the **ULG's** budget documents", but the question is about the parastatal's own revenue and its Evidence column says the parastatal's budget. Which budget is required? | **The parastatal's own [BUDGET]** | One row. Please confirm the wording of the methodology. |
| 13 | SC 11 and SC 12a name sources that cannot be in a Citation Sheet (newspaper reports, RTI or a formal data request). SC 12a says "if staffing data is not available, score 0". May the gate still allow a 0 when the website, the annual report and the budget were all read and a scan found no staffing figures? | **Yes** (for SC 12a), stricter than the methodology: three sources are required | Few rows. Answering No keeps SC 12a blank unless a person scores it. |
| 14 | A zero that rests on **what a provision says** (DPG 1a, SC 10, SC 11 and the "not in an open format" parts of DPG 5a to 5h) is not "nothing found". Should it need only the required sources, with **no scan**? | **Yes** | The scan would otherwise block every such 0, because the provision exists. |
| 15 | When the scan **blocks** a 0, the model is shown the passages and may still give a normal score from them, with the usual word-for-word quote. Is that right? | **Yes** | The blocked 0 stays blank unless the passages really support a score. |

## What I changed in the table for you to see

- **Needs a decision (19 of the original 52 rows; the 5 DPG 4a-4e rows added on 24 Nov 2026 are all drafts to decide, see the end of this file):** the "Check ..." sentence and the Evidence cell named different sources, or the Evidence cell is empty. The row uses both (the stricter). Search `needs_decision: true` in the table.
- **Source tags used:** [ACT], [RULES], [TCP] (Town and Country Planning Act), [ULG-LAW] (State Municipal Act), [BUDGET], [ACCOUNTS], [AR] (annual report), [PLANS] or [SECTORPLAN], [TARIFF], [CE-APPT], [BOARD-LIST], [WEB] (official website) and the new [CONSTITUTION].
- **Review status:** every row says `draft`. Nobody has reviewed it.

## Added on 26 Nov 2026 (the team's methodology of 24 Nov 2026), answered by the programme team in Dec 2026

The table now has 56 rows (DPG 4 became a roll-up, so its row was removed; DPG 4a to 4e were added). The new rows are drafts, like the rest. Full list of changes: [QUESTION_BANK_CHANGES_2026-11-24.md](QUESTION_BANK_CHANGES_2026-11-24.md).

| # | Question | Default | Effect of the default |
|---|---|---|---|
| 16 | **DPG 4a to 4e: scale.** The methodology scores 5 / 2.5 / 0 but the Max Score is 2. | **Answered (programme team, Dec 2026): scale the levels to 2 / 1 / 0**, for these five questions only. `scale_levels_to_max: DPG 4a, DPG 4b, DPG 4c, DPG 4d, DPG 4e` in `agent_setup/categories/parastatal.md`; a mismatch on any other question is still left for a person | Non-zero DPG 4a to 4e rows can now be scored |
| 17 | **DPG 4a to 4e: Evidence.** | **Answered: the parastatal's enabling legislation (Acts, rules or other documents).** One group `[LEGAL_BASE, RULES, REGS, SUBORD-INSTR]` (an Act or constitution document, rules, regulations or other subordinate instruments); the bank's Evidence text is set by `data/bank_text_overrides.yaml` | A 0 needs one of these in the sheet and the scan finds no publication wording |
| 18 | **DPG 4** said "all four components" but has five sub-questions. | **Answered: DPG 4 is the aggregate of five components** (4a to 4e, 2 points each, 10 in all). The bank's wording is fixed by the overrides file | None |
| 19 | **SC 6a and 7a** (and 6b and 7b): which documents are required? | **Answered: it depends on the agency's type.** A statutory agency needs its **Act and its rules**; a **company** needs the **State notification, MoA/AoA and the Companies Act**. Group token `LEGAL_SET`, applied to SC 6a, 6b, 7a, 7b. *Draft, pending the team's rule on companies.* | A 0 needs the whole set for the agency's type |
| 20 | **Parts that add up** (DPG 5a to 5h, DPG 6, and also UPD 3a, 3b, 4a, 4b, DPG 2b, DPG 7a to 7c): fixed totals? | **Answered: yes, these questions are intended to add up from their parts.** Every sum and consistency check tolerates 0.02 (`scoring/tolerance.py`) | A score that is not one of the totals is refused |
| 21 | Questions whose top level is below the Max Score; DPG 7 adds up to 9.99. | **Answered: DPG 7's 9.99 is treated as 10** (tolerance 0.02 on every sum and on the people-versus-AI match). The Master Fix List items on the bank itself are listed in [QUESTION_BANK_CHANGES_2026-11-24.md](QUESTION_BANK_CHANGES_2026-11-24.md), section 5 | None |


## The setting `missing_required_source_policy` (Dec 2026)

`block` (default): a 0 is never given while a required document is missing from the Citation Sheet (decisions 1 to 5
above). `confirm`: when every missing document is one the question's Check sentence does **not** name as the test, the
0 is given with a CONFIRM note and confidence at most Medium; a document the methodology names (a website question
names the site crawl), and a required source that exists but did not open, still block it. `scripts/policy_preview.py`
reports, for free, what each setting would do on the latest Step 2 answers.
