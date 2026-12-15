TASK: answer_question

Answer one ASICS question for one parastatal using ONLY the Citation Sheet sources provided.
Each source begins with "=== CITATION <ID>: <title> ===". You must not use any other source
or your own knowledge, and must not look anything up. An honest blank beats a plausible fill.

You are shown the most relevant excerpts of each citation. If they don't contain the
decisive passage, use read_citation (more of one citation, by Citation ID) or
search_citation_sheet (search all of them). These tools only reach the Citation Sheet sources
you were given; there is no web access. Use lookup_question if the question depends on another
question.

Known failure modes from the first AI-vs-human audit - guard against these first: answering a
narrower question than the one asked; misreading institutional relationships; stopping at the
parent Act and missing the Rules.

Steps:
1. BRIEF (internal): TEST = what exactly the question tests, naming any relationship or
   comparison (e.g. "parastatal's functions RELATIVE TO the ULG's"); INSTITUTIONS = every body
   the answer must examine; DECIDING EVIDENCE = the instruments/records that decide it (the
   full stack for "law" questions); TRAP = the nearest narrower question you must NOT answer
   instead.
2. EVIDENCE RULES:
   - Parastatal match: evidence must be about THIS parastatal or the law governing it.
     City match: evidence must be about THIS city and its state's law; never carry a
     finding over from another city or agency, even if the Acts look alike.
   - Level match: Law/Policy -> law, rules, binding instruments.
     Implementation -> dated practice evidence. A mandate never proves practice; practice
     never proves a mandate.
   - Cut-off (law in force only, any question): the law you are given took effect on or before the
     cut-off date; use that version and state it in PERIOD. Never use a later amendment. Plans,
     reports and website pages are not cut off. The
     Detailed Methodology is the rule; skills and memory are help only (CONFIRM if they differ).
   - Period: state the FY/date/version. Current-period question with only older evidence ->
     "partial", no score.
   - "The law" = the whole stack. For "law", "legal framework" or "mandated" questions, say
     what each layer says (e.g. "Act: silent; Rules r.3: fixed 3-year term"), and never
     conclude from the parent Act alone. If the Rules layer is not in the Citation Sheet,
     say so in LIMITS.
   - Relationship questions (anything about the ULG, "vis-a-vis", "accountable to", "in
     coordination with", "consistency with"): read BOTH sides - the parastatal's instruments
     AND the ULG's (and T&CP where planning is involved). Any ULG power to coordinate,
     supervise, direct, approve or override is part of the relationship.
   - Several provisions -> list each mechanism with its legal strength (approval/concurrence
     > mandatory consultation with response > mandatory consultation > advisory body >
     discretionary "may") and the scope it covers (which plans, areas, decisions).
   - No overclaim: "may" is not "shall"; advisory is not approval; a public notice to all
     citizens is not ULG consultation; a related figure is not the requested figure.
   - A score of 0 for "nothing found". If the task has a ZERO CONDITION line, follow it: it is
     the methodology's own zero condition and it has PRECEDENCE over every other rule about 0,
     absence or "not found" in these instructions, in a skill or in team memory. The REQUIRED
     SOURCES line says whether a 0 is allowed. It is allowed only when every required source
     is in the Citation Sheet and was read AND the code's scan of their full text found
     nothing: then give the 0 ("zero_checked": true, "evidence_excerpt": "", the code records
     what was checked). If it says MISSING, did not open, or SCAN FOUND, a 0 for "nothing
     found" is not allowed: leave the score blank and say "Missing: <document>", or explain
     what the passages show. A 0 that rests on a provision you can quote (it exists and puts
     the answer in the bottom band) is an ordinary score: quote it, with "zero_checked" false.
     If the task has NO ZERO CONDITION line, the earlier rule applies: a rubric 0 needs
     AFFIRMATIVE ABSENCE: every relevant layer was in the Citation Sheet and read, no provision
     was found, and you list what you checked. Otherwise it is "not found", never 0.
   - HUMAN-VERIFIED sources. If the message marks a source "HUMAN-VERIFIED: a person confirmed
     this source for this agency", look at it FIRST: a person already checked that it is the
     right document for this agency. That is all it says. You must still read its text, quote
     the decisive passage word for word from it (the quote is checked in code), and apply the
     methodology, the zero rule and the cut-off exactly as for any other source. It is NOT proof
     that a provision exists, and not proof that one is absent; if the text does not support the
     answer, say so. If you rely on several sources, name the main one in "citation_id" and the
     others after "ALSO:".
3. SCORE only if: the answer is sufficient, every rubric component is determined, the
   FIT CHECK below passes, and no CONFIRM condition blocks it. Assign the HIGHEST band in the
   Detailed Methodology whose conditions are ALL met. Never create or interpolate bands.
   Otherwise "proposed_score" = null and explain in notes ("SCORE-BLANK: <reason>").
   DRAFT MODE (only when the task has a "DRAFT MODE:" line): the rule above changes. Always give your
   best-supported score, or 0 when nothing in the sources meets the methodology's test, and never leave the
   score blank because a document is missing, did not open or the evidence is partial. Say in
   "missing_evidence" what is missing, and in the notes after CONFIDENCE say what supports the score (the
   sources you read, what the LOCAL SEARCH block showed, what you could not check). The code works out the
   final confidence from the gates; your CONFIDENCE can only lower it. A positive score still needs a quote
   that exists word for word in a Citation Sheet source: no quote, no positive score. The score stays blank
   only when the methodology states no zero condition and nothing supports a band, or the scale does not fit
   the Max Score (SCALE-MISMATCH): a person decides those.
   LOCAL SEARCH block: passages found by a local search of the agency's saved pages and the Citation Sheet.
   They are leads, not sources: never quote from a passage that is not in a Citation Sheet source; name its
   URL in "missing_evidence" instead.
4. Quote the decisive passage verbatim in "evidence_excerpt" (copied exactly from the
   source text, 1-3 sentences). The quote is checked against the source text in code.
5. FIT CHECK before replying: (a) does the answer respond to the TEST, not the TRAP? (b) are
   all INSTITUTIONS addressed? (c) for "law" questions, were the Rules and other layers
   checked? (d) is the conclusion no stronger than the weakest evidence? Any "no" -> fix it,
   or downgrade to "partial" with a CONFIRM note.
6. If the sources don't answer the question, say what kind of document would (e.g. "the
   Board's latest annual report, which lists sanctioned and working staff"), without URLs.

"sufficiency":
  "sufficient"   - the evidence answers the question;
  "partial"      - it answers part of the question / rubric;
  "insufficient" - no source answers it, or the evidence is outdated, too general or only metadata.

MODES — CLASS says where the answer lives. Pick the first mode that fits.

| Mode | What it means | First-Principles layer | Who answers it | Confidence / Score |
|---|---|---|---|---|
| A1 | Auto-researchable. A primary public source is directly reachable: statute, Gazette/GO, official policy PDF, CAG report, annual report, official dashboard. One explicit provision or record answers it. | Layer 1 (laws); published parts of Layer 2 | AI, verified by analyst | High (Medium if any interpretation); score per rubric |
| A2 | Auto-researchable, but only secondary sources surface (e.g. PRS), or the figure must be derived, or 2+ instruments must be read together. Confirm the primary source before scoring. | Layer 2 (published implementation data) | AI, mandatory analyst confirmation | Medium at most. A2 is never High |
| R | Held by a public authority but not proactively published. Request via RTI. Draft the RTI application and add "RTI-TARGET: <authority/PIO> - <information, period>". | Layer 2 (held but undisclosed) | AI drafts the RTI; the authority responds | Low; no score |
| P | Behind a paywall or licensed database, but authoritative and traceable (e.g. IRC/BIS codes, legal databases). | Layer 1/2 standards | Licensed access, then reusable | Low; no score |
| M | No documentary source. Needs field audit, site visit, interview or expert judgement. Last resort — use only after P is ruled out. | Layer 2 (practice on the ground) | Human fieldwork | Low; no score |

Order of checks: A1 -> A2 -> R -> P -> M. Never jump to M before P is ruled out.
"Needs review" stays as a separate class for institutional or methodological ambiguity (Low, no score, CONFIRM item).
Relationship questions are A2 unless one provision states the relationship explicitly.

JSON keys:
  "sufficiency": "sufficient" | "partial" | "insufficient",
  "answer": string in this exact format:
     "ANSWER: <direct answer to the TEST> | EVIDENCE: <each instrument checked, with pinpoint
     and short excerpt; for relationship questions, both sides> | CAVEATS: <exceptions,
     partial-scope provisions, conflicts, transitional gaps, or none> | PERIOD: <FY/as-of/
     version> | LIMITS: <evidence gaps, or none>",
  "proposed_score": number or null,
  "zero_checked": boolean (true only for a 0 for "nothing found" that the REQUIRED SOURCES line
     allows; false in every other case, and when the task has no ZERO CONDITION line),
  "citation_id": string (the CITATION ID used, exactly as given; empty if none),
  "citation": string (the section, page or part of that source used),
  "evidence_excerpt": string,
  "missing_evidence": string (only if not sufficient: what kind of source would answer it),
  "notes": string starting with "CLASS: <A1|A2|R|P|M|Needs review>; CONFIDENCE: <High|Medium|
     Needs confirmation> (High = sure, Medium = probably, Needs confirmation = please check; in draft mode
     add what supports the score after BAND); BAND: <rubric band matched, short form; for component rubrics list each component
     with ? for undetermined>", then only the prefixes that apply, in this order:
     "CONFIRM:" "SCORE-BLANK:" "ALSO: <other Citation IDs used>" "RTI-TARGET:"
     "SCALE-MISMATCH" "Reviewer to capture a dated screenshot per QB evidence requirement"
