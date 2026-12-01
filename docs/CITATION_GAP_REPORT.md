# Citation gap report: Bengaluru and Bhubaneswar (Parastatal)

Written for: the programme team and the AI team. Read-only analysis (1 Dec 2026): no code or data changed, no model call, no Step run, no commit. The workbook with every row is [scratch/CITATION_GAP_REPORT.xlsx](../scratch/CITATION_GAP_REPORT.xlsx).

## 1. Summary (one page)

**Scope.** 101 Bengaluru and 100 Bhubaneswar human-scored rows (DPG, SC, UPD). 139 of them cite at least one source; those 139 rows cite **225 sources** (139 Bengaluru, 86 Bhubaneswar). The AI gave an answer (Step 3 score, or the Step 2 proposal where Step 3 has none) on **42** of the 201 rows; 159 have no AI answer. Step 2 left **285** answers blank; each now carries a reason code (section 6).

**Headline.** Of the 225 cited sources, **76** sit on a row the AI answered and **149** sit on a row it did not. For the 149, the gap is mostly *not* a missing source: in 116 of them the person's source was already in the Citation Sheet, and in 73 Step 2 even used it, but the row still has no AI answer (almost always because a gate held it blank).

Where the cited sources drop out, step by step (a) to (d):

| City | Cited | (a) In the sheet | (b) Verified and Use = Yes | (c) Tagged for the question | Read by Step 2 | (d) Used by Step 2 | On a row the AI answered |
|---|---|---|---|---|---|---|---|
| Bengaluru | 139 | 111 | 103 | 105 | 103 | 87 | 60 |
| Bhubaneswar | 86 | 64 | 56 | 25 | 41 | 33 | 16 |
| Both | 225 | 175 | 159 | 130 | 144 | 120 | 76 |

(c) and the later columns are counted among the sources that are in the sheet. Bhubaneswar's drop at (c) is the tagging gap: only 25 of its 64 in-sheet sources are tagged for the question they were cited for (Bengaluru: 105 of 111).

### The five biggest reasons a human citation did not become an AI answer

| # | Reason | Cited sources (rows with no AI answer) | Rows | Fix (Master Fix List ID) | Built? | Rows that could become answerable: upper bound | …if it is the only blocker found |
|---|---|---|---|---|---|---|---|
| 1 | Gate: zero rule, required document missing: complete site crawl | 48 | 33 | S1-01 (website mapping with a page budget), S1-02 (website inventory), S1-03 ('search complete: yes/no'), S2-03 (absence after a complete crawl is the answer for disclosure questions), S3-01 | Not built. The setting that would soften this gate (S2-02) exists but is off | 63 zero / 22 points | 55 zero / 12 points |
| 2 | Not in the Citation Sheet | 33 | 26 | S1-01 (website mapping), S1-05 (every domain and portal), S1-09 (full text of an Act or rule that will not open), S1-19 (structured upload of the manual team's sources), MR-06 / IN-07 (laws outside the agency's own Act) | Not built (all 'To do') | 11 zero / 15 points | 0 zero / 0 points |
| 3 | Gate: zero rule, required document missing: founding documents (Act, Rules, constitution) | 15 | 13 | S2-02 (a missing founding document is a CONFIRM item, not a reason to withhold a score, unless the methodology names it), S1-09, S1-17 (completeness gate), IN-07 / IN-08 (legal map) | Partly: `missing_required_source_policy = confirm` is built but switched off (today: block) | 17 zero / 3 points | 15 zero / 2 points |
| 4 | Gate: a required source did not open | 14 | 12 | S1-09 (fetch an Act or rule that will not open from India Code, the gazette or dpal), S1-10 (OCR scans or send to a person), S2-01 (list unopened sources as CONFIRM notes) | Not built | 23 zero / 4 points | 16 zero / 1 points |
| 5 | In the sheet, not Verified or Use = No | 12 | 11 | S1-19 (structured upload of the manual team's sources) is the nearest; no Fix List ID names 'a person-cited source left at Human Verification Required': proposed new item | Not built | 7 zero / 4 points | 0 zero / 0 points |

Reading the last column: reasons 2 and 5 show 0 because every row they touch is also held by a gate. Fixing Step 1 alone frees none of them; the gate (reason 1, 3 or 4) must move too. This is why the fix order matters: the gate fixes come first, the retrieval fixes alongside.

The last two columns count human-scored rows with no AI answer, split by the person's score. **Upper bound** = rows where this reason is one of the blockers: other reasons may still block them, and an answer is not necessarily the right answer. The last column counts only the rows where this is the *only* blocker found, so removing it alone would leave nothing else in the way. A human zero that the AI could reach through a gate is where a false zero is also possible (section 7).

1. **Gate: zero rule, required document missing: complete site crawl** (48 sources, 33 rows). Fix: The methodology names the crawl as the test, so the gate is right to hold until a complete crawl is recorded. Build the crawl and its coverage flag; then a zero is allowed. IDs: S1-01 (website mapping with a page budget), S1-02 (website inventory), S1-03 ('search complete: yes/no'), S2-03 (absence after a complete crawl is the answer for disclosure questions), S3-01. Status: Not built. The setting that would soften this gate (S2-02) exists but is off.
2. **Not in the Citation Sheet** (33 sources, 26 rows). Fix: Step 1 finds the document: map the whole site, add the other domains, fetch Acts and rules from India Code, the State gazette and dpal, and read the people's sources in as inputs. IDs: S1-01 (website mapping), S1-05 (every domain and portal), S1-09 (full text of an Act or rule that will not open), S1-19 (structured upload of the manual team's sources), MR-06 / IN-07 (laws outside the agency's own Act). Status: Not built (all 'To do').
3. **Gate: zero rule, required document missing: founding documents (Act, Rules, constitution)** (15 sources, 13 rows). Fix: Switch the policy on for documents the methodology does not name as the test; fetch the Act, Rules or constitution at Step 1 for the rest. IDs: S2-02 (a missing founding document is a CONFIRM item, not a reason to withhold a score, unless the methodology names it), S1-09, S1-17 (completeness gate), IN-07 / IN-08 (legal map). Status: Partly: `missing_required_source_policy = confirm` is built but switched off (today: block).
4. **Gate: a required source did not open** (14 sources, 12 rows). Fix: Retry the document from another official copy, OCR it, or send it to a person marked 'needs human read'. IDs: S1-09 (fetch an Act or rule that will not open from India Code, the gazette or dpal), S1-10 (OCR scans or send to a person), S2-01 (list unopened sources as CONFIRM notes). Status: Not built.
5. **In the sheet, not Verified or Use = No** (12 sources, 11 rows). Fix: Most of these are rows Step 1 left at 'Human Verification Required' (some added by the manual team themselves). Mark a source a person cited as Verified, Use = Yes, at upload, or have Step 1 open it. IDs: S1-19 (structured upload of the manual team's sources) is the nearest; no Fix List ID names 'a person-cited source left at Human Verification Required': proposed new item. Status: Not built.

Master Fix List note: the 'Status' column of the list reads 'To do' for every fix, including S2-09, S3-03, S3-04, S3-06 and item 10, which the last change built (commit 4343bbb). I have treated those five as built, as you said, and everything else as not built.

### What stage can fix each gap

| Stage that can fix it | Sources BLR | Sources BBSR | Sources total | Rows BLR | Rows BBSR | Rows total |
|---|---|---|---|---|---|---|
| Step 1: not in the Citation Sheet, or in it but not usable or not readable | 36 | 30 | 66 | 4 | 13 | 17 |
| Step 2: in the sheet, usable, not read (tagging or ranking) | 0 | 15 | 15 | 0 | 7 | 7 |
| Gates: a rule blocked the row (named in the reason table) | 63 | 32 | 95 | 46 | 27 | 73 |
| Judgement: the source was read and the row still has no answer | 1 | 1 | 2 | 0 | 1 | 1 |
| Became an AI answer (source used and the row answered) | 39 | 8 | 47 | 31 | 10 | 41 |
| No human citation on the row (cannot be traced) | - | - | - | 20 | 42 | 62 |
| **All** | **139** | **86** | **225** | **101** | **100** | **201** |

Where the gap shows at Step 2 (not tagged) the fix is made in Step 1 (S1-12), since the Master Fix List files a fix under the stage where it is made. A cited source is counted once, at the stage that can fix it. A row is counted once, at the *most downstream* stage among its unused sources: a row goes to Step 1 only if none of its cited sources was in the sheet and usable; otherwise to Gates if a rule blocked it, then Step 2, then Judgement.

## 2. Rows the AI answered: did it match the person, and with which source?

| City | Section | Human-scored rows | Match, human's source | Match, different source | Match, no human link | Match, nothing cited | No match | AI did not answer |
|---|---|---|---|---|---|---|---|---|
| Bengaluru | DPG | 52 | 8 | 4 | 0 | 0 | 7 | 33 |
| Bengaluru | SC | 33 | 8 | 0 | 0 | 0 | 0 | 25 |
| Bengaluru | UPD | 16 | 2 | 0 | 0 | 1 | 2 | 11 |
| Bengaluru | All | 101 | 18 | 4 | 0 | 1 | 9 | 69 |
| Bhubaneswar | DPG | 51 | 1 | 1 | 0 | 0 | 2 | 47 |
| Bhubaneswar | SC | 33 | 2 | 0 | 0 | 0 | 0 | 31 |
| Bhubaneswar | UPD | 16 | 1 | 2 | 0 | 0 | 1 | 12 |
| Bhubaneswar | All | 100 | 4 | 3 | 0 | 0 | 3 | 90 |
| Both | All | 201 | 22 | 7 | 0 | 1 | 12 | 159 |

Of the 42 rows the AI answered, **22** match the person using a source the person also cited, **7** match using a different source (the AI found an equal source), **1** match but the person gave no link, so the source cannot be compared, and **12** do not match. A match is within 0.02 (the app's own rule, `scoring/tolerance.py`). 'Human's source' means the AI's main citation, an 'other source used', a source it named under ALSO, or the Step 3 link, resolves to a URL the person cited.

So the AI usually needed the person's source: only a minority of its matches came from a different one.

## 3. Counts by reason, per city and section

Every cited source, by reason (a). Columns are city and section. Includes the sources that did become an AI answer, for scale.

| Reason | BLR DPG | BLR SC | BLR UPD | BBSR DPG | BBSR SC | BBSR UPD | Total |
|---|---|---|---|---|---|---|---|
| Not in the Citation Sheet | 16 | 7 | 5 | 12 | 5 | 5 | 50 |
| Gate: zero rule, required document missing: complete site crawl | 24 | 9 |  | 17 |  |  | 50 |
| Used by Step 2; the AI answered | 25 | 9 | 5 | 3 | 2 | 3 | 47 |
| In the sheet, not Verified or Use = No | 5 |  | 3 | 4 | 4 |  | 16 |
| In the sheet, not tagged for the question |  |  |  | 13 | 2 |  | 15 |
| Gate: zero rule, required document missing: founding documents (Act, Rules, constitution) | 1 | 5 | 4 | 2 | 3 |  | 15 |
| Gate: a required source did not open |  | 4 | 4 | 4 | 2 |  | 14 |
| Gate: scan hit blocks a zero | 4 | 2 | 4 | 1 |  |  | 11 |
| Gate: zero rule, required document missing: other documents (annual report, budget, accounts, plans, CE appointment) |  |  | 2 |  |  | 2 | 4 |
| Gate: zero rule, required document missing: company documents (notification, MoA/AoA, Companies Act) |  |  |  |  | 1 |  | 1 |
| Read, did not decide the answer (status Partially Answered) |  |  |  | 1 |  |  | 1 |
| Read; the AI answered from another source |  |  | 1 |  |  |  | 1 |
| **All cited sources** | 75 | 36 | 28 | 57 | 19 | 10 | 225 |

Human-scored rows by reason with no AI answer. A row can have several reasons, so the columns do not add to the row total.

| Reason | BLR DPG | BLR SC | BLR UPD | BBSR DPG | BBSR SC | BBSR UPD | Total |
|---|---|---|---|---|---|---|---|
| Gate: zero rule, required document missing: complete site crawl | 26 | 13 |  | 31 | 15 |  | 85 |
| Gate: a required source did not open |  | 4 | 3 | 6 | 10 | 4 | 27 |
| Not in the Citation Sheet | 3 | 5 | 3 | 9 | 4 | 2 | 26 |
| Gate: zero rule, required document missing: founding documents (Act, Rules, constitution) | 1 | 6 | 2 | 4 | 3 | 4 | 20 |
| Gate: scan hit blocks a zero | 6 | 2 | 5 | 2 |  |  | 15 |
| In the sheet, not Verified or Use = No | 1 |  | 2 | 4 | 4 |  | 11 |
| In the sheet, not tagged for the question |  |  |  | 8 | 2 |  | 10 |
| Gate: zero rule, required document missing: other documents (annual report, budget, accounts, plans, CE appointment) |  |  | 1 | 2 |  | 4 | 7 |
| Gate: zero rule, required document missing: company documents (notification, MoA/AoA, Companies Act) |  |  |  |  | 3 |  | 3 |
| No gate; Step 2 status Partially Answered |  |  |  | 2 |  |  | 2 |
| Read, did not decide the answer (status Partially Answered) |  |  |  | 1 |  |  | 1 |
| **Rows with no AI answer** | 33 | 25 | 11 | 47 | 31 | 12 | 159 |

## 4. Human sources that are not in the Citation Sheet

| Reason class | Bengaluru | Bhubaneswar | Total |
|---|---|---|---|
| Not found (named, no link) | 17 | 10 | 27 |
| On a different site | 10 | 9 | 19 |
| Not found (never reached) | 0 | 2 | 2 |
| No public document | 1 | 0 | 1 |
| Not found (seen, not kept) | 0 | 1 | 1 |
| **All** | 28 | 22 | 50 |

How these were classed, from what the workbooks record and with no network fetch: **On a different site** = the host is none of the agency's own sites and no host in its sheet rows (for example Bhubaneswar's citizen-services portal); **Not found (never reached)** = a document or page on a host the sheet already uses, with no record that Step 1 ever saw the URL (`links.db`); **Not found (seen, not kept)** = Step 1 saw the URL but it never became a row; **Not found (named, no link)** = the person wrote a name with no link and no title in the sheet matches; **No public document** = the person pointed to an attachment, RTI reply or other non-public item. **JavaScript, Scan, Certificate or block**: none of the cited URLs has a record in the Needs Attention sheet, the Technical Log or the Parastatals notes saying so, so the count is 0; I did not guess a class the files do not record. Checking these needs a fetch, which this task excludes (see caveats).

Named references with no link that I matched to a sheet row by title and year (not by URL): 39. They are flagged in the workbook (column 'Matched by').

## 5. Sources the AI used that the person did not cite

| How the AI used it | Useful | Not useful (AI answered, score differs) | Cannot assess (no AI score) | Total uses |
|---|---|---|---|---|
| main citation | 18 | 5 | 35 | 58 |
| other source used | 73 | 17 | 154 | 244 |
| named in ALSO | 13 | 1 | 386 | 400 |
| **All** | 104 | 23 | 575 | 702 |

702 uses of 109 different sources (a use is one source on one human-scored row). Rule: *useful* = the AI answered the row, the person did not cite this source, and the AI's score matches the person's within 0.02; *not useful* = the AI answered and the score differs; *cannot assess* = the row has no AI score, so the source cannot be judged. 'Named in ALSO' is the model's own list of further support, not a source it relied on, so read the first two rows as the firm ones. 140 of the 702 uses are the shared laws attached to every agency (ALL-01, ALL-02, ALL-03: the Governance Act, the Odisha Development Authorities Act, the Companies Act); the rest are agency pages and documents. A source can be useful without being the deciding one, so 'useful' overstates a little.

Where the AI answered and relied on a source the person did not cite (113 uses), the score matched the person in **91**. The full list is in the workbook, sheet 'AI used, not human'.

## 6. Reason codes on every blank Step 2 answer (25 Nov run)

Applied read-only with `reason_codes.step2_reason`, using the flags rebuilt from each answer's Notes and from the same zero-gate check the app runs (`source_requirements.decide_zero`, policy: block). The 25 Nov run pre-dates the codes, so none was stored in the files.

| Reason code | Bengaluru | Bhubaneswar | Total |
|---|---|---|---|
| Search incomplete | 57 | 82 | 139 |
| Key source inaccessible | 35 | 28 | 63 |
| In the sheet but does not decide the answer | 27 | 33 | 60 |
| Left for a person | 9 | 9 | 18 |
| Not published by the government | 2 | 3 | 5 |
| **All blank answers** | 130 | 155 | 285 |

Human citations that did not become an AI answer, by the code on their row:

| Reason code on the row | Bengaluru | Bhubaneswar | Total |
|---|---|---|---|
| Search incomplete | 56 | 44 | 100 |
| Key source inaccessible | 23 | 20 | 43 |
| In the sheet but does not decide the answer | 0 | 6 | 6 |

The code sits beside every cited source in the workbook (sheet 'Human citations', column 'Step 2 reason code'). Two things to read it with: **Search incomplete** is what the app calls a missing required document (`zero_state = missing`), and **Key source inaccessible** includes a scan hit as well as a source that did not open (the code maps both to it); the report names the gate separately in column (e) so the two are not confused.

## 7. The held rows, reconciled with `scripts/policy_preview.py`

`policy_preview` finds **175** answers held by the zero gate (both cities). Under `confirm` it would give a zero on **1** and keep **174** blocked. Its 175 are a subset of the 285 blanks above: the other blanks are rows without a zero rule, or held for other reasons.

| What the remaining gap is | Bengaluru | Bhubaneswar | Total |
|---|---|---|---|
| Crawl | 54 | 52 | 106 |
| Missing document | 0 | 11 | 11 |
| Judgement | 28 | 15 | 43 |
| Cannot tell | 1 | 13 | 14 |
| **Rows still blocked** | 83 | 91 | 174 |

Of the 174 rows still blocked: 148 have a person's score, 92 have at least one human citation, 84 have a human citation in the sheet, and 82 have one in the sheet and usable (Verified, Use = Yes, saved copy).

**Crawl** = Step 1 has not produced the document or the crawl the gate needs (or a required source did not open). **Missing document** = the person also cited nothing public for it. **Judgement** = a usable human source was in the sheet (or a scan hit awaits a call), so a person or ruling, or a tag, decides it. **Cannot tell** = no person's score on the row.

Rows still blocked where a human citation was in the sheet and usable, by the held category:

| City | What holds it (policy_preview) | Remaining gap | Rows |
|---|---|---|---|
| Bengaluru | complete site crawl | Crawl | 27 |
| Bhubaneswar | complete site crawl | Crawl | 20 |
| Bengaluru | scan hit or a required source that did not open | Judgement | 11 |
| Bengaluru | Rules | Judgement | 8 |
| Bhubaneswar | constitution document | Judgement | 5 |
| Bengaluru | scan hit or a required source that did not open | Crawl | 4 |
| Bhubaneswar | scan hit or a required source that did not open | Judgement | 3 |
| Bhubaneswar | company documents (notification, Companies Act) | Judgement | 1 |
| Bhubaneswar | other (PLANS) | Judgement | 1 |
| Bhubaneswar | other (PLANS, AR) | Judgement | 1 |
| Bhubaneswar | scan hit or a required source that did not open | Crawl | 1 |

People's scores on the rows still blocked: Crawl: 69 zero, 34 points, 3 none; Missing document: 10 zero, 1 points, 0 none; Judgement: 27 zero, 7 points, 9 none; Cannot tell: 0 zero, 0 points, 14 none.

Reading it: the crawl is the largest single block and it is where a zero is *right* to be withheld today, because the methodology names the crawl as the test. The person's points on the same kind of row are the false zeros the gate prevents. `confirm` helps almost nowhere here (one row), as `policy_preview` already says; the fix is the crawl (S1-01, S1-02, S1-03, S2-03).

## 8. Method and caveats

- **Human citations**: every URL (and every named reference) in the person's 'Source Link or Evidence Document' cell, for every human-scored row in `scoring/2027/merged/PARASTATAL_{UPD,SC,DPG}_human.xlsx`, Bengaluru and Bhubaneswar. URLs are compared after the app's own `normalise_url`.
- **(a)** in the city's latest Sources workbook (25 Nov), under the agency or 'All parastatals'. **(b)** Verification Status = Verified and Use for Answers? = Yes. **(c)** the question ID is in the row's Question IDs. **(d)** Step 2 used it: main citation, 'Other sources used', or named under ALSO; 'read' = listed under 'Citations reviewed'. **(e)** the first test that fails, in this order: not usable (b), dated after the cut-off, no saved copy, the row stopped before any source was read (gate), read (gate or status), not tagged, ranked out of the 8 kept. All parsed from the 25 Nov Step 2 workbooks' Notes.
- **Trimmed**: Step 2 notes say 'Long documents were reduced' on almost every row, so it cannot separate one source from another; it is shown as a flag, not a reason by itself.
- **Reason codes** are rebuilt, not read from the files (see section 6). Where the gate state is `allowed` and the row is still blank, the code comes from the status.
- **Matched by title**: a person's name for a document, with no link, was matched to a sheet row by year and shared words; check these in the workbook.
- **Gate zero rule, required document missing** is the sheet's own word for a missing required document, usually the whole-site crawl. It is a gate, not a verdict that the document does not exist.
- **Not covered**: the JavaScript, scan and certificate classes need a live fetch to confirm. They are 0 here only because the files record none.
- **Inputs**: Sources workbooks `ASICS_{Bengaluru,Bhubaneswar}_Sources.xlsx`; answers `answers/20261125-075942-d140` (Bengaluru) and `answers/20261125-085427-87a4` (Bhubaneswar); Step 3 `scoring/2027/ai/PARASTATAL_*_AI.xlsx`; Master Fix List `ASICS 2027 Master Fix List-vf.xlsx`, sheet Fixes.
