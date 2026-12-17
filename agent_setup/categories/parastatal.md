---
name: parastatal
title: Parastatal
scoring_code: PARASTATAL
# What is assessed in each city: the parastatal agencies Step 1 discovers.
unit: parastatal
question_bank: data/question_banks/Parastatal_ASICS_Question_Bank.xlsx
# This category's folder inside outputs/: outputs/Parastatal/cities/<City>/
outputs: Parastatal
# Scored in copies of the team's templates, one file per section (Step 3 fills a copy of each).
scoring_templates:
  - scoring/2027/templates/Parastatal_UPD_Template.xlsx
  - scoring/2027/templates/Parastatal_SC_Template.xlsx
  - scoring/2027/templates/Parastatal_DPG_Template.xlsx
# Law in force (Acts, rules, regulations, notifications) may only be used in the version that took
# effect on or before this date. It is decided per source, in every question. Plans, reports,
# minutes and website pages are never cut off. A later law stays in the Citation Sheet.
law_cutoff: 2026-08-31
# A source whose effective date is unknown: "confirm" (use it with a CONFIRM note, Confidence at
# most Medium) or "block" (treat it like a later source).
undated_law_policy: confirm
# on: a score of 0 is allowed only when every source the question requires is in the agency's
# Citation Sheet and was read (data/question_source_requirements.yaml); otherwise the score stays
# blank and the note says "Missing: <source>". Set to off to go back to the earlier behaviour.
required_sources: on
# on: a source a person has verified (Citation Sheet column "Human-Verified?" = Yes) is marked for the
# AI, pinned among the sources it reads, and an answer that rests on it is "Answered — Human-Verified
# Source". The app still opens and saves every such link and the AI still has to quote it word for
# word. Set to off to stop using the mark (the column itself is always kept).
human_verified_sources: on
# Step 1 also opens the menu links of each agency's confirmed official home page, one level deep, up
# to this many pages (0 = off). A crawl counts as complete only when every menu link was captured;
# without a complete crawl no zero is allowed for a "is it on the website?" question.
crawl_max_pages: 15
# strict (the default): any menu link that did not open makes the crawl incomplete, so website
# questions stay blank. lenient: a dead link whose text and address name no topic word (budget,
# report, tender, RTI, charter, board, plan ...) is ignored; a dead link that does stays a problem.
# To switch, change the word, save, and restart the app.
crawl_incomplete_on_dead_link: strict
# The site crawl (src/asics_agent/crawl/): on = Step 1 crawls each agency's own website: a priority pass
# (every menu link, then pages on RTI s.4 disclosures, finance and budget, services, grievance, board and
# officers, rules and Acts; the keywords are in data/priority_pages.yaml), then breadth-first to the depth
# below. A crawl is COMPLETE only when every topic page and document is read or listed as inaccessible
# AND the last site_crawl_saturation pages fetched added no new topic page. The caps are safety limits:
# when one is hit the crawl is INCOMPLETE and says which. It costs no model call. Switched OFF until the
# crawled pages can be promoted into the Citation Sheet (Stage 2c): a website question needs both a complete
# crawl and a [WEB] row, and the older menu-link crawl above still supplies the rows.
site_crawl: off
# Which link decider ranks the menu links the crawl opens first (and the deep crawl's queue): rules = the
# link decision hook (src/asics_agent/crawl/decide.py, words from the Efficient Search Framework), off = the
# old ranking (topic words, then page order), exactly as before. Change the word, save, restart the app.
link_decider: rules
site_crawl_pages: 150
site_crawl_minutes: 12
site_crawl_attempts: 400
site_crawl_depth: 3
site_crawl_priority_pages: 40
site_crawl_saturation: 30
site_crawl_host_requests: 1200
# Pagination on a list page (Next, numbered pages, ?page=N, /page/N, PageIndex=N): the site crawl follows the
# pager's links up to this many pages per list and this many per agency (they count in the page and time
# budget above; the depth does not grow along a pager chain). A Load More button is seen but not clicked, and a
# pager cut by a cap is not fully followed: either one on a topic page makes the crawl INCOMPLETE and names the
# list in the SITE-CRAWL note and in Site Pages, column Pagination. A table paged on screen (DataTables, all
# rows already in the page) is not a pager.
site_crawl_pager_per_list: 10
site_crawl_pager_per_agency: 30
# Which pages the site crawl read become Citation Sheet rows (crawl/promote.py, rules only, no model): at most
# this many per target (rows already there for a target count against it, so 15 RTI pages cannot push out
# Finance) and this many per agency, on top of the menu rows. Every row costs one source-assessor call. The
# Site Pages sheet says "cut by cap" for an eligible page that did not fit. The site crawl never sends scanned
# PDFs for model reading: scans and old Office files stay on Site Pages as "needs human read".
# site_crawl_pages and site_crawl_minutes are shared with the menu pass (the menu pages count once; the time the
# menu pass used is taken off). To crawl one city only, tick "Also crawl each confirmed website deeply" in the
# Step 1 run controls (or --deep-crawl); site_crawl itself stays off here.
site_crawl_promote_per_target: 5
site_crawl_promote_per_agency: 40
# The staged fetch for a link the plain check cannot open: retries and the http/https/www forms, then a
# headless Chromium render (JavaScript pages, certificate errors on official hosts), then the Wayback
# Machine for a 404, a 5xx or a site that cannot be reached. Every copy is marked in the Citation Sheet's
# Copy Type column. off = the plain check only.
staged_fetch: on
# An archived copy older than this many days is marked "stale archive" and is not used (Human
# Verification Required). An archived copy of any age may support a positive finding but never a zero, a
# required source or a complete crawl.
archive_max_age_days: 365
# A link that failed every stage is not tried again for this many hours (0 = always try again).
failure_cache_hours: 24
# Time cap, in minutes, for the retry, browser and archive stages in one run; links after it get the
# plain check only and Needs Attention lists them as "not retried this run" (0 = no cap).
fetch_time_cap_minutes: 20
# Shared cache (outputs/_cache): a page opened in one city or step is reused for this many days
# (0 = never reuse). Scan-read documents never expire.
fetch_cache_max_age_days: 30
# Scan reading: the most one run spends (US$) on Claude reading scanned PDFs. Documents are read
# legal texts and required sources first; one that does not fit is skipped whole and Needs Attention
# lists its pages and cost (0 = off).
scan_reading_budget_usd: 5.00
# How long Step 1 waits (minutes) for a scan-reading batch. If it is not finished, the row says "scan
# reading in progress" and the next Step 1 or re-check collects the result.
scan_batch_wait_minutes: 20
# Scale mismatch: a question whose methodology lists a level above its Max Score (DPG 4a to 4e list 5 / 2.5 / 0 but
# score out of 2). The team's answer (Nov 2026): scale these five, not the whole bank. Values: off (nothing is scaled:
# a score above the Max Score is left for a person with the reason "scale mismatch"), on (every question's levels are
# scaled in proportion to its Max Score), or a list of question codes: only those are scaled (5 becomes 2, 2.5 becomes 1,
# 0 stays 0, in the prompts and in the allowed-scores check).
scale_levels_to_max: DPG 4a, DPG 4b, DPG 4c, DPG 4d, DPG 4e
# What a score of 0 does when a required document is not in the Citation Sheet. block (the default, today's behaviour):
# no zero, the score stays blank and the note says "Missing: <document>". confirm: the zero is given with a CONFIRM note
# (confidence at most Medium) unless the methodology names that document as the test (the document in its Check
# sentence; a question that tests the website names the whole site crawl). A required source that exists but did not
# open still blocks the zero. A positive score is never blocked by a missing document.
missing_required_source_policy: block
# strict: a gate that is not met (required source missing, unread, a relevant scan hit, an incomplete crawl) leaves the
# score blank. draft: every such gate lowers the CONFIDENCE and sets a flag instead; the model always proposes its
# best-supported score or 0 and says what is missing; High = sure, Medium = probably, Needs confirmation = please
# check; a person reviews the Needs confirmation rows (Review Queue sheet). A blank stays only for "Left for a person",
# "Scale mismatch" and "No zero condition". Archived or partial-scan copies never support a High score or a Medium zero.
answer_mode: draft
shared_rules: shared-rules
steps:
  1:
    discover: parastatal-discovery
    profile: website-profiler
    sources: citation-builder
    assess: source-assessor
  2:
    answer: answer-writer
  3:
    score: question-scorer
---
The parastatal agencies that serve each city: Water Supply entities, Public Bus Transport entities,
development authorities and others. Step 1 discovers them, checks each one's official website
and builds its Citation Sheet; Step 2 answers the Parastatal question bank (UPD, DPG and SC
sections), each applicable question separately for every parastatal; Step 3 fills a copy of each of the team's UPD, SC and DPG
scoring templates, one row per city and parastatal.
