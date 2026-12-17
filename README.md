# ASICS Assessment

A tool for Janaagraha's **Annual Survey of India's City-Systems (ASICS)**. Every ASICS
**category** (ULG and Parastatal) goes through the same three steps. You choose a **city**
first, then a **category**:

1. **Step 1: Find sources.** Give it a city. It works out what to assess (for Parastatal, the city's parastatals, found by the agent itself; for ULG, the city's urban local government), checks each one's official website, and builds a **Citation Sheet** of official sources for the question bank. **Your team then reviews the Sources workbook**: untick parastatals or sources, and add sources you know about.
2. **Step 2: Answer questions.** Every answer uses **only** the reviewed Citation Sheet and names the **Citation ID** it relies on. It includes a verbatim quote, where to find it, and a saved copy of the page.
3. **Step 3: Score.** Each answer is scored from its citation in the expert team's scoring workbook, by the AI and by interns, side by side.

Choose the city, then the category, in the app's sidebar (**City**, **Category**). There are two
categories:

- **ULG** (Urban Local Government): each ULG question is answered once per city.
- **Parastatal**: each applicable question is answered separately for every parastatal in the city.
  The parastatals can differ between cities; the questions and question codes are the same.

UPD, SC and DPG are **sections** inside a category's question bank, not categories. Each category
has its own question bank, agents, city folders and scoring workbook, set in
`agent_setup/categories/` (see [Categories](#categories-ulg-parastatal-and-new-ones)).

This README has two parts:

- **[For the research team](#for-the-research-team)**: using the app and reviewing results. No technical knowledge needed.
- **[For developers](#for-developers)**: setup, how it works, and how to extend it.

---

# For the research team

## Opening the app

Double-click **`Start ASICS.command`** (Mac) or **`Start ASICS.bat`** (Windows) in the project
folder. A black window opens, then the app opens in your web browser. **Keep the black window
open** while you work; close it when you're done.

> If you see "This computer isn't set up yet", ask your developer to follow
> [Setting up a new computer](#setting-up-a-new-computer).

The **Home** page shows the three steps and where each city is up to in every category, for
the city and category chosen in the sidebar (the app remembers your choice). To learn the app, tick **Practice with sample data** on Step 1. It uses two made-up
cities, costs nothing, takes seconds, and shows every step.

## Running several categories and steps at once

**Assess → Run steps** runs everything for your cities in one go. Choose:

- **Cities**: any cities in the city register (the sidebar's city is pre-selected).
- **Categories**: ULG and Parastatal (every category in `agent_setup/categories/` is listed).
- **Steps**: 1 Find sources, 2 Answer questions, 3 Score (any of them).

Each step runs for every chosen category before the next step starts: Step 1 for Parastatal,
Step 1 for ULG, then Step 2 for both, then Step 3 for both. The **Current run** page shows each
stage and its outcome.

Two review points, both on by default (under **Review and options**):

- **Pause after Step 1** so the team can review the Sources workbooks before anything is
  answered. When Step 1 is done, review each city's workbook in **City files** (choose its
  category in the sidebar), save it, then press **Continue to Step 2**.
- **In Step 1, review the parastatals found** before their sources are researched (Parastatal
  only).

A stage only does what's possible: Step 2 needs the city's Sources workbook, and Step 3 only
scores cities whose Step 2 is up to date. Cities that aren't ready are listed, not forced
through. The Step 1, 2 and 3 pages are still there for running one step of one category
with more options (sections, single questions, earlier workbooks).

## Finding your files

Open **`outputs/START_HERE.xlsx`** (or **Open START_HERE.xlsx** on the Home page). It has one row
per city and category: how far it has got, what to do next, and its latest workbooks, which
you can click to open. Its second sheet explains every folder.

```
outputs/
  START_HERE.xlsx          start here
  Parastatal/              one folder per category
    cities/Bengaluru/
      ASICS_Bengaluru_Sources.xlsx      Step 1: review and edit this one
      answers/<run>/ASICS_Parastatal_Bengaluru_Phase2.xlsx   Step 2 (newest run = latest)
      evidence/  history/  checks/  …   kept automatically; you don't need to open them
    batches/  practice/
  ULG/                     the ULG category's folder (an older outputs/UPD/ still works)
  _app/                    the app's own files (error log, uploads)
  _old/                    files from earlier versions
scoring/2027/ai/PARASTATAL_<SECTION>_AI.xlsx   Step 3: the AI's copies of the team's UPD, SC and DPG templates
```

## The city register

The list of cities is one Excel file, `data/cities/ASICS_Cities_and_Parastatals.xlsx`. Open it
from the app's **City register** page.

- **Cities sheet:** one row per city: City, State, and City government (ULG). That's all the tool needs.
- **Parastatals sheet (optional):** add a parastatal here only if you want to be sure the agent includes it. The agent finds the rest itself.
- **Don't add website links.** The tool finds and checks every link itself.
- **Other names (optional):** other spellings used in scoring workbooks, comma separated (e.g. `Bangalore` for Bengaluru), so scores match the right city.

After saving, press **Check again** on the City register page. Any mistakes are listed in
plain language, and a mistake in one city never stops the others.

## Step 1: Find parastatals and sources

> For the ULG category there are no parastatals to find: Step 1 checks the
> city government's official website and builds the Citation Sheet straight away.

1. Open **Step 1 · Find sources** in the sidebar, pick the cities and sections, and press **Start Step 1**.
2. For each city the agent:
   - **Finds the parastatals.** It researches the state portal, the urban development department, the city government's site and official Acts, then adds the register's parastatals.
   - **Checks each parastatal's official website.** Every candidate website gets a score out of 100, with the reasons listed. See [How the official website is checked](#how-the-official-website-is-checked).
3. **Review screen, once for all cities.** You see each parastatal: why it was included, its website and score, the law that created it, and its status. Untick any you don't want researched, then press **Continue**. Unticked ones stay in the Sources workbook, marked *Include? = No*.
4. The agent **builds the Citation Sheet** for each parastatal. It searches for official sources for the questions, then runs a second, targeted search for any question still without a source. Every link is opened and checked.

The result is one **Sources workbook** per city, in **City files**:

| Sheet | What it's for |
|---|---|
| **How to Use** | Instructions |
| **Needs Attention** | Problems to check, in plain language |
| **Parastatals** | Every parastatal: **Include?** (Yes/No), Found By (Agent or Your team), website and **Website Check** score with reasons, Act, status, and the Yes/No facts that decide which questions apply |
| **Citation Sheet** | Every source, with a **Citation ID** (e.g. `BWSSB-07`), link, saved copy, what it's useful for, Verification Status, Authority Score, and **Use for Answers?** (Yes/No), and last **Human-Verified?** (Yes, or blank) |
| **Coverage** | Which questions have a source, and which have none yet |

## Reviewing the Sources workbook

Open it from **City files** with **Open the Sources workbook in Excel**. Then:

- **Parastatals:** set **Include?** to No to leave one out. To add one, add a row with its ID, name and Type, and leave Found By empty.
- **Citation Sheet:** open each link, or its saved copy, and set **Use for Answers?** to No for anything unsuitable. Links that failed the check start as No. To add a source, add a row with Parastatal (an ID from the Parastatals sheet, or `All parastatals`; in a ULG workbook, the ID on the ULG sheet), Source Title, Official URL and What This Source Is Useful For. Leave Citation ID empty; it is filled in automatically. Your links are opened and checked the same way as the agent's.
- **Links the tool couldn't open (*Human Verification Required*):** many government websites block automated tools. Open the link in your browser, save the page or PDF as `evidence/manual/<Citation ID>.pdf` (or `.html` / `.txt`) in the city's folder, for example `outputs/cities/Bengaluru/evidence/manual/BWSSB-07.pdf`, and set **Use for Answers?** to Yes. Run Step 1 again (or Step 2): the tool reads your saved copy, checks that it has readable text, and marks the row *Verified*, with a note that your team verified it. If the copy can't be used (a scanned PDF with no text, an India Code summary page, a login page, or a file name that matches no Citation ID), **Needs Attention** and the **Citation Sheet** tab in **City files** say why.
- **Human-Verified?** (the last Citation Sheet column, Parastatal only): set it to **Yes** for a source a person has already checked. The app still opens and saves it and the AI still has to quote it word for word; the mark never replaces the quote or the zero rule. The AI looks at such a source first, and an answer that rests on it shows the status *Answered — Human-Verified Source*. Step 1 never clears the mark. If the app cannot open the link, Needs Attention asks you to save a copy by hand; if the assessor doubts it, the row stays in use and Needs Attention asks for a look.
- **Coverage:** questions marked *No source yet* will be answered *Insufficient Evidence* unless you add a source.
- **Your Notes** columns are never overwritten.

Save and close the file when you're done. You can run Step 1 again at any time, for example
to look for new sources. It keeps your decisions, your rows and your notes, and saves the
previous version in a `history` folder first.

### While it runs

The **Current run** page says **"Working, nothing for you to do right now"** while the agent
works. The **Right now** table shows what each parastatal is doing, for example *"Checking
links: 6 of 14 done"*, and when it last changed. Building the Citation Sheet takes several
minutes per parastatal, and up to 4 are worked on at once.

**Keep the laptop open, ideally plugged in.** While a step runs, the app stops the computer
from going to sleep on its own, but closing the lid still puts it to sleep, and a sleeping
computer pauses the run.

When the agent needs you, the page shows an **Action needed** banner with **Continue**
buttons. That's the only time you need to do anything.

If nothing has changed in the **Updated** column for more than 20 minutes, tell your
developer. Slow websites and slow research calls are stopped automatically (after 1 minute
and 15 minutes respectively) and reported in **Needs Attention**, so a run shouldn't get stuck.

## Step 2: Answer questions

Open **Step 2 · Answer questions** in the sidebar, pick the cities, and press **Start Step 2**. For each city you can
see how many parastatals and citations are ready.

- Answers use **only** Citation Sheet rows marked *Use for Answers? = Yes*. There is no other research.
- Each answer names its **Citation ID**, quotes the source word for word, and says **Where to Find It**.
- If nothing in the Citation Sheet answers a question, the answer is *Insufficient Evidence*, and **Source Needed** says what kind of document would answer it. Add one to the Citation Sheet and run Step 2 again.

Each Step 2 run creates a new **answers workbook** for the city, in **City files**.

## Viewing results in the portal

You don't need to open Excel just to look. On **Home**, press **View** on a city, or open
**City files**, for these tabs:

| Tab | What you see |
|---|---|
| **Overview** | Parastatals, citations ready, questions with a source, and a chart of answer status per parastatal |
| **Parastatals** | Each parastatal with its website, Website Check score, Act and status |
| **Citation Sheet** | Every source, searchable and filterable. Click one to see its notes and saved text. |
| **Coverage** | Which questions have a source, per parastatal |
| **Answers** | Choose a run, filter, and click a question to see the answer, citation, where to find it, and the **quote highlighted in the saved source** |
| **Files** | Open or download the workbooks |

**Re-check links** shows its results on screen too, including earlier re-checks. The portal
only shows what's in the workbooks; to change anything, open the workbook in Excel.

## Draft mode, the Review Queue, the Reviews page and the Eval page

In **draft mode** (the Parastatal setting `answer_mode: draft`) every applicable question gets a draft score with a
confidence label, and a person checks what needs it. A badge on the Step 2, Step 3, Scores, Reviews and Eval pages
shows the mode (**draft** or **strict**). The labels:

- **High** = sure. **Medium** = probably. **Needs confirmation** = please check.

**Where the mode is set, and how to change it.**

- The mode lives in `agent_setup/categories/parastatal.md`, on the line `answer_mode: draft` (or `strict`).
- `Start ASICS.command` has **no mode option**. It only starts the app.
- The app reads the setting **when it starts**. To change the mode: edit that line, save the file, then close the
  app (close the black window) and start it again.
- To run once in another mode without editing the file, set the environment variable `ASICS_ANSWER_MODE`
  (`draft` or `strict`) before you start the app. It overrides the file. `.env.example` has a commented line.

**Which mode made a file.** Each file now records its mode, so you can see if Step 2, Step 3 and the setting
match:

- Step 1: `sources_summary.json`. Step 2: `run_summary.json`. Step 3: the `.ai_info.json` next to each AI file.
- The Sources and Step 2 workbooks have a last sheet, **Run Info**: question bank file, bank hash and version, answer
  mode, cut-off date, model and run id. The app does not read it. The AI template files get no extra sheet: their
  `.ai_info.json` holds the same facts.
- An older file that does not say shows **unknown**, never "strict".
- The **Step 3** page (AI scoring tab), the **Scores** page (Compare) and the **Eval** page show the mode of the
  files on screen and a warning when Step 2, Step 3 and the setting now differ. The Compare workbook's Summary sheet
  has a **Mode** row.

The Step 2 workbook (and the Compare workbook) has a **Review Queue** sheet: the rows to check, sorted by Review
Priority (1 = check first; drafted zeros come last so they can be confirmed in bulk), with what to check and three
columns for the reviewer: **Reviewer Decision** (Agree, Change, Disagree), **Reviewer Score** and **Reviewer Comment**.

**Reviews page** (no terminal needed):

1. Upload the reviewed Step 2 workbook. The page shows how many rows are Agree, Change, Disagree, have no decision,
   have no Reviewer Score, or have a draft that changed since the reviewer saw it.
2. **Import** saves the decisions to `outputs/reviews/reviews.jsonl`: one decision per city, agency and question (the latest
   wins), so importing the same workbook twice adds nothing. The earlier file is kept in `outputs/reviews/history/`.
3. **Write the Final files** builds `scoring/<year>/final/PARASTATAL_<SECTION>_FINAL.xlsx` in the team's templates (the
   earlier file is kept in `final/history/`). **Final score = the reviewer's score when there is one, else the AI's draft.**
   The AI's own scoring files are never changed, so draft and final stay separate.

Each row of a Final file is labelled in the template's **Additional Comments** column and in the **Final status** sheet:

| Label | Meaning |
|---|---|
| Reviewed: Agree / Change / Disagree | the reviewer's score is final (the draft for Agree) |
| Disagree, no score (draft shown) | the reviewer disagreed but typed no score: the draft stays visible and is **not** a final score until a score is entered |
| Reviewed, score to enter by hand | a calculated question (its points come from Yes/No inputs), so a typed score cannot be written: enter it by hand |
| Draft only | no reviewer decision: the AI's draft is the score |

**Scores page: Draft or Final.** When Final files exist (`scoring/<year>/final`, made on the Reviews page) the Scores page shows
an **AI side** switch. **Draft** reads the AI's own files (`scoring/<year>/ai`); **Final** reads the Final files (the reviewer's
score where there is one, the draft elsewhere). Final is the default only when a Final file exists for every section and none is
older than its AI file (otherwise Step 3 ran after the review and Draft is the default, with the reason shown). A label says what
is on screen: "Showing FINAL scores" or "Showing DRAFT scores". The Consolidated view, the Compare tab and the Compare workbook all
follow the switch; the Compare workbook of a Final view is `<City>_human_vs_final.xlsx`, so the draft's file is never overwritten.

**Eval page**: the numbers of `scripts/eval_report.py` without Excel. Three tabs: **Numbers** (strict and draft side by side),
**Rows** (one row per human-scored question: person's score, Step 2 and Step 3 scores, Match, Points off, confidence; filters and a
CSV download) and **Citations** (every link people cited: in the Citation Sheet, usable, tagged for the question, read and used by
Step 2, and the reason it stopped). The headline **Citation coverage** counts each cited link once (per city and agency): found by
the app alone, with the team's links added, and not captured. It shows coverage, agreement, false zeros, the share
to check and the average error by confidence label, city, section and step, with a **strict** run and a **draft** run side
by side, and a button that runs the report (free: no model call) and writes `scoring/<year>/evals/eval_results_<date>.xlsx`.

## Reviewing the answers

| Sheet | What it's for |
|---|---|
| **How to Review** | Instructions, plus what every Status means |
| **Needs Attention** | Problems to fix, in plain language; *Must fix* items first |
| **Citation Sheet** | The list the answers were allowed to use |
| **Parastatal Scoring - &lt;City&gt;** (or **Scoring - &lt;City&gt;** for long names) | One row per parastatal and question |
| Technical Log | For your developer; ignore it |

For each answer:

1. **Citation ID** tells you which Citation Sheet row it relies on. Click the **Citation URL**.
2. Read **Where to Find It**, for example *"Page 12 of the PDF, under the heading 'Section 16. Plans'"*.
3. Press **Ctrl+F** (Windows) or **Cmd+F** (Mac) and paste the **Search Phrase** to find the **Evidence Excerpt**.
4. If the page has changed, click **Open saved copy**.
5. Choose **Agree**, **Disagree** or **Needs change** in **Reviewer Decision**, and add a comment.

**Class**, **Confidence** and **Rubric Band** come from the start of each answer's Notes, where the AI writes `CLASS: …; CONFIDENCE: …; BAND: …`. They can be filtered, and Class and Confidence have dropdowns. If one is missing or not an allowed value (Class: A1, A2, R, P, M, Needs review; Confidence: High, Medium, Low), its cell is left blank and the Notes say so, starting "Reviewer:". A2 with High confidence is flagged the same way, since A2 is never High.

Rows are coloured: **green** is answered, **amber** needs a person to look, **red** means no evidence, and **grey** is not applicable.

## How the official website is checked

Each candidate website is opened and scored. The Website Check column lists every point:

| Signal | Points |
|---|---|
| Government web address (gov.in / nic.in) | +40 |
| Linked from other government websites | +20 for one, +30 for two or more |
| Opens properly and shows real content | +10 |
| Says it is run by the government, or is hosted by NIC | +10 |
| Lists a government email address (also written as `name[at]dept[dot]gov[dot]in`) | +10 |
| Has Right to Information (RTI) / PIO details | +5 |
| Its social media account is also linked from a government page | +5 |
| Its name or short name is in the web address or page title | +5 |
| A directory, Wikipedia, blog or social media page | always 0 |

**70+ = Official. 50–69 = Probably official**: used, but flagged for you to confirm. **Below 50
= Not confirmed**: not used as the official website, but sources are still researched from
other official sites. A website that doesn't open scores at most 49, but a gov.in / nic.in
address with the parastatal's own name is still treated as **Probably official**, and flagged
for you to open and confirm (many government sites are slow or don't open in the automatic
check).

**Website Status** (the last column of the Parastatals sheet) says whether the site is proven to be this
agency's own. A score alone is not proof: every karnataka.gov.in site can reach 70. A website is
**confirmed** only when all three hold: the score is 70 or more; the agency's name, an alias or its short
name is in the page title, a heading or the footer (Bangalore and Bengaluru count as the same; a government
email address does not count); and the address is gov.in / nic.in, or a fetched gov.in / nic.in page names
the agency next to a link to it. Anything else is **proposed**: open the site and, if it is the agency's own,
set the cell to *confirmed* (your choice is kept on the next run). A site on another domain is never
confirmed without such a government page, and two different sites that both pass are left to you. A website
the source search saved as a Citation Sheet row ("Official Parastatal Website") for an agency that has none
is rated the same way and added to the sheet; the site crawl uses it from the next Step 1 run. An address no
search returned (a lead) is only checked by our own code, and a page that merely mentions it, such as
Wikipedia, is never cited. An older workbook without the column is read as *confirmed* where its check said
Official, and *proposed* otherwise. The Technical Log also shows a web search or fetch that came back from the
API as an error (for example `max_uses_exceeded`).

**Website discovery (Step 1).** The discovery step also finds each agency's own home page in the same step: it
looks at gov.in, nic.in and the state portal first, and may search the open web only to find the home page.
Our own code (no model) opens and rates each home page. A deep link or a PDF is cut back to the home page.
**Nothing from a proposed website is used for answers.** A source on a proposed website that is not a gov.in /
nic.in address is set to *Use for Answers = No* ("website not confirmed"); a source on a proposed gov.in / nic.in
website keeps its Use for Answers but gets the note *CONFIRM: website not confirmed, check it is the right
agency* and its answers are capped at Medium confidence. The source finder is not given a proposed website's
domain, and a proposed website is not crawled. On the review screen, the proposed websites are grouped under
**Check these websites**: tick *Website is correct* (your tick counts as confirmed) or type the right address;
the choice is saved in the Parastatals sheet and kept on the next run. Confirmed sites free their rows on the next
Step 1 run.

## Lists with "Next", numbered pages or "Load more" (the deep site crawl)

When a page of an agency's own website shows a list in several pages, the deep crawl follows the pager's own links (`rel="next"`, `?page=N`, `/page/N`, `PageIndex=N`, and the numbered links in a pager), up to **10 pages per list and 30 per agency** (`site_crawl_pager_per_list` and `site_crawl_pager_per_agency` in `agent_setup/categories/parastatal.md`). These pages count in the shared page and time budget, and following a pager does not use up the crawl's depth. A chain stops when a page adds no new link. The crawl never clicks anything. A **Load more** or **View all** button with no address, a pager whose links are drawn by script, and a pager cut by a cap are marked *open*. An open pager on a topic page (or a page below one) makes the crawl note say `SITE-CRAWL: incomplete` and name the list, so the zero gate stays closed; on a gallery or news list it only shows in the Needs Attention list. A table paged on screen (DataTables, all rows already in the page) is not a pager. Site Pages has a **Pagination** column for each list page.

## How links are checked

1. **Only links found by a web search, or added by your team, are used.** A link the AI writes from memory or pieces together is thrown away.
2. **Each exact link is opened separately**, the way a browser would, without changing it. It must show real, readable content. An error page, a login or captcha page, a data feed, or an India Code page showing only a summary of an Act doesn't count.
3. **Anything uncertain goes to a person.** Pages that need JavaScript, scanned PDFs and links that jump to another website are marked *Human Verification Required*, scored 0, and start as *Use for Answers? = No*. A person can then save the page themselves (see [Reviewing the Sources workbook](#reviewing-the-sources-workbook)). A saved copy has to pass the same content checks, and a later automatic check that fails never undoes it; if the automatic check starts working, its fresh copy is used instead.
4. **A copy of every page that passes is saved**, and every quote is matched against it word for word.

## Giving the agents more context (Team memory)

Some things the agents can't find on the web: where a parastatal hides its budget, a recent
renaming, a local term, a website to ignore. Add these as **notes** on the app's **Agent
setup** page (Team memory tab), or as `.md` files in `agent_setup/memory/`:

- **General:** used in every run.
- **One city:** used only when that city runs.
- **One category:** used only for that ASICS category (**ulg** or **parastatal**); add a new category (e.g. Mobility) when that work starts.

You can narrow a note to some parastatals, sections, agents or steps. Notes are **guidance,
not evidence**: answers still quote the Citation Sheet, and each answer lists the notes it used
in **Team Context Used**. Saving keeps the previous version, and archiving removes a note from
use without deleting it. The **Preview** tab shows exactly which notes an agent would receive.

## Checking links again later

Open **Re-check links**, pick a Sources or answers workbook, and press **Re-check now**. You get
a copy with **Link Still Opens?** and **Quote Still on Page?** columns. Your original is not
changed.

## Step 3: Score

Step 3 comes **after Step 2**. A city can be scored only once Step 2 has answered it, and only
while its Sources workbook hasn't changed since. If it has, run Step 2 again first. The
**Step 3 · Score** page shows which cities are ready.

**Evidence comes only from Steps 1 and 2.** Each question is scored from its Step 2 answer and
the reviewed Citation Sheet; the AI does no web research in Step 3. Checked in code:

- The AI must name the **Citation ID** its score rests on: a reviewed, verified Citation Sheet
  row for that agency.
- Its **quote** must appear word for word in that source's saved text. If not, its inputs are
  discarded and the row is left for a person.
- The **document name and link** in the scoring workbook are copied from the Citation Sheet,
  never written by the AI. The page number comes from where the quote was found.
- Where Step 2 found **no evidence**, the AI isn't asked. The row is left for a person, with
  the kind of source that is missing.

Scores are kept in Excel, in the expert team's scoring workbooks: one per category, all with
the same layout. The workbook's own formulas turn the inputs into points, roll sub-questions
up to main questions, and main questions up to the overall score. The AI and people fill in
the **same cells** in separate copies, so their scores are directly comparable. People's
scores are the golden dataset for checking the AI.

Step 3 works the same for every category: it scores from that category's own Step 2 answers
and Citation Sheet. For Parastatal the scoring workbook has one row per city and agency; for
UPD, one row per city.

### On the Step 3 · Score page

**AI scoring:** choose cities that are ready (and, to try it out, a few questions), then
**Start Step 3**. It runs in the background; you can leave the page. A city counts as
**Scored** on Home after a run over all questions. Try **Practice with sample data** first:
it uses the practice cities, so run a practice Step 1 and Step 2 before it.

**The one workbook to use** is the category's scoring workbook, `scoring/2027/ai/<CODE>_ai.xlsx`
(e.g. `PARASTATAL_ai.xlsx`), shown first when Step 3 finishes, with **Open** and
**Download**. Start from its first sheet, **Scores (start here)**: one row per question and
agency (or city).

| Columns | What they are |
|---|---|
| Question, Row, Question text | what is being scored, and for whom; click the question code to open its calculation sheet (each has a link back) |
| AI score, Max score | the points the workbook's formulas give for the AI's inputs |
| **★ Your score, ★ Your comments** (yellow) | your own score where you check or disagree; kept when the AI scores again |
| Agrees with AI? | Yes / No (red) once you've entered a score |
| **Final score**, **Score used** | your score where you entered one (*Expert (overrides AI)*, green), otherwise the AI's: **this is what the totals use** |
| Status | *Scored by AI*, or *Left for a person* (orange): filter on it to see what's left |
| Step 2 status, Step 2 answer, Citation, Link, Quote | the evidence the score rests on |
| AI's reasoning, Why left for a person | the AI's explanation, or why it didn't score |

Your score counts: each question sheet's **Points** use your score wherever you entered one
(the AI's own points stay in its **AI points** column), so the summary, city and ASICS totals
update as you type in Excel. Save and close the workbook, then press **Update scores** on the
Scores page to refresh the portal and the results workbook.

The other sheets are the experts' scoring workbook itself (one per question, plus the summary
that adds the scores up). They are calculation sheets: nobody needs to type in them. The page also previews the Scores sheet
(**See the scores here**). Other files (all cities side by side; a technical log) are under
**Other files**.

**People's scoring (interns, in the experts' full workbook):**

1. **Open the assignments workbook.** One row per intern and set of questions: Category,
   Intern, Questions (`UPD1a, UPD1b`, or `UPD1*` for UPD1 and its parts), Cities (names, or
   `All`). To split a question, give two interns the same question with different cities.
2. **Make interns' copies.** Each intern gets a file with their rows highlighted in yellow
   and other questions hidden. For Parastatal, only cities Step 2 has answered are included.
   A **Step 2 evidence** sheet lists, for every row, the Step 2 status, Citation ID, source,
   link and quote. Existing copies are never replaced.
3. Interns fill in their copies in Excel: the input the row above each column asks for
   (e.g. YES / NO), the evidence and comments.
4. **Merge and calculate** (as often as you like). Only what interns typed is copied, never
   formulas. Two interns giving different answers for the same cell, or an answer that isn't
   allowed (e.g. "maybe" where YES / NO is asked), are listed under **Needs a look**.

The **Scores** page (under Results) shows city scores from people and the AI side by side,
every question's score, and **Only where people and AI differ**. It is view only; scores are
changed in Excel.

A city's category score is its overall score in that workbook; for Parastatal it is the
average of the city's agencies. The ASICS score is the average of the categories (equal
weights). "?" means nothing is scored yet; yellow cells in Excel are provisional.

Everything lives in `scoring/2027/` (the older path; see the templates section below for Parastatal):

| Folder | What's in it |
|---|---|
| `templates/` | the experts' scoring workbooks, one per category |
| `assignments/` | `ASICS_2027_Scoring_Assignments.xlsx`: which intern scores which questions for which cities |
| `human/` | one copy per intern per category (interns work only in their own copy) |
| `merged/` | everyone's work put together and calculated, with a **Merge report** sheet |
| `ai/` | the AI's copy, and `runs/` with a log of every row (Step 2 status, citation, quote, why) |
| `results/` | `ASICS_2027_Scores.xlsx`: city × category scores from people and the AI, and the ASICS score |
| `evals/` | how closely the AI agrees with people, after each AI run |

**Calculating needs LibreOffice** (free, from libreoffice.org). It runs in the background;
nobody needs to open it. **Check workbooks** lists anything that would stop scores adding
up: a sheet whose name and code differ, missing columns, cities that don't match the city
register.

### Methodology and the cut-off for law in force

- **The Detailed Methodology is the rule**, in Step 2 and Step 3. It reaches the model word for word. Skill and memory files are help
  only; if one disagrees with the methodology, the AI follows the methodology and adds `CONFIRM: <file> says X, the methodology says Y`.
  Step 2's BAND (the methodology level or part an answer rests on) is checked against the methodology's levels and parts; a mismatch
  adds a `CONFIRM:` note. Step 3 writes "Methodology: <band>" at the start of the Scorer Comments and checks it the same way.
  A question whose methodology is only a placeholder note is left for a person (DPG 4 was one until 24 Nov 2026;
  it is a roll-up over DPG 4a to 4e now). A question whose methodology lists a level above its Max Score (DPG 4a to 4e: 5 / 2.5 / 0
  against 2) is not guessed: with `scale_levels_to_max: off` a score above the Max Score is left for a person
  ("scale mismatch"); `on` scales the levels of every question in proportion to the Max Score, and a list of codes scales those
  questions only. The Parastatal category lists `DPG 4a` to `DPG 4e` (the programme team's answer, Dec 2026: 5 / 2.5 / 0 become
  2 / 1 / 0). DPG 6 (Part A 5 + Part B 5) takes 0, 5 or 10. Every sum and score comparison uses one tolerance, 0.02
  (`scoring/tolerance.py`): DPG 7's 9.99 counts as 10.
- **A blank score always has a reason** (`reason_codes.py`, eight fixed reasons: search incomplete; key source inaccessible; pending
  ruling (reserved for the rulings file); left for a person; scale mismatch; not in the Citation Sheet; in the sheet but does not
  decide the answer; not published by the government). Step 2 writes it in the answers sheet's **Blank Reason** column and counts
  it on Needs Attention; Step 3 appends `[Reason: ...]` to its last line of the Scorer Comments, counts it on the Scores page
  ("Needs a look") and on the Compare workbook's Needs Attention sheet. A blank without a reason is a "Final check" line.
  Consistency checks (`final_qa.qa_answers`, `template_scoring.consistency_problems`): a band without a score, status/score
  mismatches, a citation (also those named after `ALSO:`) that is not in the Citation Sheet.
- **`missing_required_source_policy: block | confirm`** (default `block`): `confirm` lets a zero stand, with a CONFIRM note, when
  the missing document is not the one the methodology names as the test. `uv run python scripts/policy_preview.py` shows, for
  free, what each setting would do on the latest Step 2 answers. `docs/OUTPUT_COLUMNS_AUDIT.md` audits every answer-sheet column.
- **Cut-off for law in force, decided per source.** `agent_setup/categories/parastatal.md` sets `law_cutoff: 2026-08-31` and
  `undated_law_policy: confirm`. The Citation Sheet has two more columns, **Effective / As-of Date** (when the cited text or version
  took effect, or its "amended up to" date; never the page's "last updated" or "Last Checked") and **Cut-off Check**
  (`ok`, `later`, `unknown`, `Bill-draft`), filled by Step 1's source assessor. Older sheets load without them.
  The cut-off applies only to **law in force** (Acts, rules, regulations, notifications), and `cutoff.is_legal_instrument` decides it
  per source, in every question (Law/Policy or Implementation). A legal instrument is a source typed Enabling Act / Legislation,
  Regulations / Bye-laws or Secondary Legal Text (PRS), or one with a legal tag ([ACT] [RULES] [REGS] [AMEND] [TCP] [ULG-LAW]
  [CROSSLAW] [BOARD-LAW] [JURIS] [CONSTITUTION] [NOTIFICATION] [GENERAL-LAW]) that is not a website page. A source typed Official
  (Parastatal) website or tagged [WEB] is never legal, and a Government Order tagged only TARIFF or CE-APPT is not legal. Plans,
  reports, minutes, project lists and website pages are implementation evidence: no cut-off, whatever their date. For a legal
  source: a `later` one is not shown to the model and cannot be cited; a Bill or draft is not law in force; an `unknown` one
  (including one with only a year) is used with a CONFIRM note and Confidence at most Medium (`undated_law_policy: block` treats it
  like `later`); if every available source is a `later` or Bill law, the answer is **Human Verification Required** with
  `PENDING FETCH: <reason>` (never invented). A source that is not law with no date gets no note. The same test is used by the zero
  gate. Step 3 applies the same rule and leaves the row for a person ("Cut-off"). The date 21 Sep is used nowhere. The setting is shown on **Run steps** and recorded in
  `run_summary.json`, `sources_summary.json` and the AI file's `.ai_info.json`. The ULG has no cut-off unless its category file sets one.
- **Old Citation Sheets:** `uv run python scripts/date_citation_sheets.py` fills the two columns into a **copy**
  (`ASICS_<City>_Sources_dated.xlsx`, never the original) from the existing status text, free of cost, and reports how many rows it
  could date (a year without a day stays `unknown` and is counted separately).
- The **Question bank check** also lists help files that name a question no bank has, and questions with an empty level or a placeholder
  methodology.

### Step 3 in the team's templates (Parastatal)

The Parastatal category is scored in the team's three scoring templates
(`scoring/2027/templates/Parastatal_UPD_Template.xlsx`, `_SC_` and `_DPG_`; listed under
`scoring_templates` in `agent_setup/categories/parastatal.md`). Step 3 makes a **copy of each**
and fills it in the way a person would, so people and the AI can be compared side by side:

- one file per section: `scoring/2027/ai/PARASTATAL_UPD_AI.xlsx`, `PARASTATAL_SC_AI.xlsx`,
  `PARASTATAL_DPG_AI.xlsx` (the category is in the name because the ULG's own file is
  `UPD_ai.xlsx`), laid out exactly like the template, with a row per city and parastatal;
- the AI writes only the **input columns** the template asks for (Yes/No parts, numbers, a
  choice, or the points where the template takes typed points), the **evidence** (source link,
  chapter, provision, clause, page, latest information) and the **comments**. It never writes a
  formula, a header or another sheet. Each value is checked against the column's own allowed
  values first: a bad one is reported on the Step 3 page and not written;
- the template's **own formulas calculate the score**. They are recalculated with LibreOffice
  and the file is checked against the one before (tables, validations, protection, names...);
  if anything differs, or LibreOffice is missing, the uncalculated file is kept and the page
  says the score calculates when the file is opened in Excel;
- a new city or parastatal gets the template's own Configuration row (the same in all three
  files) and a row under each question that applies to it. Other cities' rows are never
  touched; a copy of the file is kept in `ai/history/` before every change;
- **typed points** must be one of the question's allowed scores, exactly as a person would type them into
  the Points cell (which takes 0 to the Max Score): `UPD 1a` (methodology 10 / 2.5 / 0, Max Score 5) allows
  5 / 2.5 / 0. Nothing is converted; a score that is not allowed is not written and is listed as an issue with
  the question, the value and the allowed scores. Questions whose parts are added up (for example `DPG 5a-5h`,
  `UPD 3a`) keep the range check only. `docs/AI_COVERAGE.csv` shows each question's `score_levels`;
- `SC 1` and `SC 3` follow their template formula, which scores from at least 2 valid years: the row is written
  when 2 or more years have every figure ("Based on 2 of 3 years" is added to the comment); fewer is left for a
  person. A header that is a formula (not plain text), empty or repeated stops that question with a "template
  problem" message instead of being dropped;
- a calculated question is written only when every input its score needs has a value, so a
  missing figure never shows as a calculated 0. Questions that need other cities' data (a
  benchmark: SC 2, 12a, 12b) are left for a person;
- `PARASTATAL_<SECTION>_AI.ai_info.json` records who scored (AI), the model, the agent-setup
  fingerprint (prompt version), the question bank version and the template it was made from.

The rules for evidence are unchanged: Step 2's answer and its Citation ID only, a quote that is
in the saved page word for word, nothing from the web.

**People's files** are uploaded in the app: **Step 3 > People's scoring** (no copying files into
folders, and nothing needs Excel on the server):

1. Choose the section (UPD, SC or DPG), type the **scorer's name** (it is typed, never taken from
   the file name) and drag in one or more filled templates. Only plain `.xlsx` files are accepted
   (no macros), up to 25 MB; they are read with openpyxl only, so no macro or formula runs.
2. Each file gets a **preview** before anything is stored: which template it matches, the sheets
   and rows read, rows with a score, rows and sheets ignored and why, formula cells with no saved
   value (save the file in Excel first), retired or changed questions, values the template does not
   allow, and cities or parastatals the register does not know. A file from the wrong template gets
   a plain-language error.
3. **Save** stores it as an immutable submission:
   `scoring/2027/human/<category>/<section>/submissions/<timestamp>_<scorer>_<hash8>.xlsx` with a
   sidecar `.json` (uploader, scorer, date, file hash, template hash, question bank version, rows
   read, issues) and an `index.json` registry. Nothing is overwritten or edited; the same file
   uploaded twice is recognised and not stored twice; every stored file has a download button.
4. **Merge and calculate** builds `scoring/2027/merged/PARASTATAL_<SECTION>_human.xlsx` from the
   submissions (derived and re-runnable; the template's formulas calculate it). A blank never
   overwrites a value. A person who uploads again replaces only their own earlier values, for the
   rows in the new file (the earlier file is kept). If two people give different scores or inputs
   for the same question and row, both are listed under **Needs a look**, nothing is chosen for
   them, and that row stays blank until they agree. A calculated question is merged only when all
   its inputs are filled, and a city or parastatal the register does not know is not merged.
5. The Scores page reads the merged files.

**Cities and parastatals the register does not know.** The preview has a **Cities and parastatals** table:
each name as written in the file, the register's match (exact, an "Other name", a close spelling or none)
and a choice: **Map to existing**, **Add as new** or **Skip**. "Add as new" keeps the place in people's
scoring only (you give its state, and the type when the file does not say; nothing is invented): the register
is not touched, the Scores page shows it as "Not in register - AI cannot score yet", and the AI still needs
the register for Steps 1-3. "Map to existing" can also write the name into the register as an "Other name"
(one cell; a copy of the register is kept in `data/cities/history/`). Choices are saved with the submission,
pre-filled the next time the same spelling appears (you can change them), and used by every merge; skipped
rows are listed after the merge. **Names to add to the register** lists what the research lead would add by
hand, with a CSV download. Row labels match whatever the dash, spaces or capitals ("Bengaluru - BWSSB" =
"Bengaluru – BWSSB").

The assignments workbook and **interns' copies** are optional: put `PARASTATAL` in the Category
column of the Assignments sheet, questions like `UPD*`, `SC 1`, `DPG 5*`, and **Make interns'
copies** makes a copy of each section's template with the rows ready (yellow) and a Step 2
evidence sheet. The workbook can be downloaded, edited and uploaded back (the old one is kept in
`assignments/history/`). `uv run python scripts/scoring.py merge` does the same merge from the
command line. On a server, set `ASICS_HOSTED=1` to hide the "Open in Excel" buttons; every file
has a Download button either way.

The **Scores** page then shows, for the city and category chosen in the sidebar (read-only):

- **Consolidated**: *People | AI | Difference*, like `Parastatal_Consolidated_Scoring.xlsx`: each
  section out of 10 per city and the total (the average, only when every section has a score),
  per parastatal, and per question with the main question's roll-up;
- **Compare**: question by question and parastatal by parastatal, both scores, the difference,
  a status (both / only people / only AI / retired / question changed) and the evidence side by
  side, with **Only where they differ**; a percentage shows only from 20 compared rows;
- **Files**: downloads of the AI's workbooks and the compare workbook (also written by
  `scripts/compare_human_ai.py`, with the consolidated views as extra sheets), and what was read
  and ignored in each file. A note says when the people's file, the AI's file and the question
  bank in use do not match.

ULG will work the same way once it has templates: the views are driven by the category's
templates and its unit (one row per city for the ULG). A category without `scoring_templates`
keeps the older workbook path above (`scripts/make_scoring_skeleton.py` drafts one).

The old Parastatal draft workbook and its AI copy are kept in `scoring/2027/templates/archive/`
and `scoring/2027/ai/archive/`.

---

# For developers

## Setting up a new computer

1. Install [uv](https://docs.astral.sh/uv/). On a Mac: `brew install uv`.
2. In the project folder:

   ```bash
   uv sync
   ```

   ```bash
   cp .env.example .env
   ```

   Then set `ANTHROPIC_API_KEY` in `.env`.

   Step 1 opens links drawn by JavaScript in a headless Chromium browser. Download it once on
   each computer (about 100 MB; without it the app still runs and Needs Attention says the
   browser stage was skipped):

   ```bash
   uv run playwright install chromium
   ```

   Nothing else is installed by hand: `uv sync` also brings the PDF tools (`pypdf`, `pypdfium2`). The
   app keeps one shared copy of every page and every scanned document it reads in `outputs/_cache/`
   (ignored by git; safe to delete, it is rebuilt), so a second city or step does not download or pay
   for the same thing twice.
3. Run the tests (offline, free):

   ```bash
   uv run pytest
   ```

4. Double-click `Start ASICS.command` to test the launcher. The first time, macOS may need right-click → **Open**.

The app only accepts connections from this computer (`.streamlit/config.toml`), because it
uses the API key.

## Other ways to run it

The app directly:

```bash
uv run streamlit run app.py
```

Step 1 for a city from the terminal (repeat `--city`, or use `--all-cities`):

```bash
uv run python scripts/run_pipeline.py --step sources --city Bengaluru
```

Step 2 from the terminal:

```bash
uv run python scripts/run_pipeline.py --step answers --city Bengaluru --pillar DPG
```

A free check of the question bank and register for every city:

```bash
uv run python scripts/run_pipeline.py --step sources --all-cities --checks-only
```

Re-check a workbook's links:

```bash
uv run python scripts/recheck_links.py "outputs/Parastatal/cities/Bengaluru/ASICS_Bengaluru_Sources.xlsx"
```

LangGraph Studio, with graphs `step1_sources` and `step2_answers`:

```bash
uv run langgraph dev
```

## How it works

```mermaid
flowchart TD
    subgraph S1["Step 1: sources_master.py"]
        IC1[initial_checks] --> PD[parastatal_discovery<br/><i>discover → profile × parastatal<br/>(website trust check)</i>]
        PD --> CS{{confirm_scope<br/><i>human review</i>}}
        CS --> LA[links_agent × parastatal<br/><i>re-test → research → fill gaps</i>]
        LA --> FS[finalize_sources<br/><i>QA · Sources workbook</i>]
    end
    FS --> SW[(Sources workbook<br/>reviewed and edited by the team)]
    SW --> IC2
    subgraph S2["Step 2: answers_master.py"]
        IC2[initial_checks] --> PC[prepare_citations<br/><i>check team-added rows</i>]
        PC --> ANS[answer_UPD / answer_DPG / answer_SC / answer_GENERIC<br/><i>× parastatal × question, Citation Sheet only</i>]
        ANS --> FA[finalize_answers<br/><i>roll-ups · QA · answers workbook</i>]
    end
```

- **Two master agents,** [agents/sources_master.py](src/asics_agent/agents/sources_master.py) and [agents/answers_master.py](src/asics_agent/agents/answers_master.py), handle one city each and route between phases with plain Python.
- **The Excel handoff** is [sources_workbook.py](src/asics_agent/sources_workbook.py). It reads, writes and merges the Sources workbook, keeping the team's decisions, rows, notes and Citation IDs across re-runs.
- **Several cities** run through `BatchRun` in [runner.py](src/asics_agent/runner.py), one after another. Step 1 has a single review for all cities, and the app and CLI both use it.
<<<<<<< HEAD
- **Files** go to `outputs/<Category>/cities/<City>/`: the Sources workbook, `evidence/` (saved copies and text, shared by all steps), `history/`, `answers/<run>/` and `checks/`. Batch indexes go to `outputs/<Category>/batches/<id>/`; the app's own files to `outputs/_app/`. `outputs/START_HERE.xlsx` is rewritten after every run ([outputs_index.py](src/asics_agent/outputs_index.py)); `scripts/tidy_outputs.py` moves an older outputs folder into this layout.
=======
- **Files** go to `outputs/cities/<City>/`: the Sources workbook, `evidence/` (saved copies and text, shared by both steps; `evidence/manual/` holds copies the team saved by hand), `history/`, `answers/<run>/` and `checks/`. Batch indexes go to `outputs/batches/<id>/`.
>>>>>>> main

| Sub-agent | File | What it does |
|---|---|---|
| Initial checks | [initial_checks.py](src/asics_agent/agents/initial_checks.py) | Loads the question bank, the register and the city's Sources workbook |
| Parastatal discovery | [parastatal_discovery.py](src/asics_agent/agents/parastatal_discovery.py) | Finds parastatals (merged with the team's), profiles each in parallel, rates candidate websites |
| Website trust check | [links/trust.py](src/asics_agent/links/trust.py) | The scoring table above, computed in code from the page, the fetched government pages ("backlinks") and the access check |
| Links agent | [links_builder.py](src/asics_agent/agents/links_builder.py) | Re-tests earlier rows, researches sources, then a gap-filling pass for uncovered questions |
| Section answer agents | [sections/](src/asics_agent/agents/sections/) | Answer from the Citation Sheet only, citing a Citation ID; the quote is verified against the saved page |
| Roll-up + final QA | [rollup.py](src/asics_agent/agents/rollup.py), [final_qa.py](src/asics_agent/agents/final_qa.py) | Sum MQs where the methodology says so; `qa_sources` / `qa_answers` checklists |

### Agents, prompts, skills and memory: `agent_setup/`

Everything the model is told lives in [agent_setup/](agent_setup/), described in
[agent_setup/README.md](agent_setup/README.md). [agent_setup.py](src/asics_agent/agent_setup.py)
reads it:

- `call_json(services, "<agent>", …)` in [llm.py](src/asics_agent/llm.py) loads `agent_setup/agents/<agent>.md` and builds the system prompt (shared rules + skills + task prompt). It binds web tools only if `web_research: true`, and passes the agent's `effort`.
- Memory notes matching the call's `MemoryScope` (city, parastatals, sections, agent, step) are added at the top of the message; `scope.used` records them. The size limit is `ASICS_MEMORY_MAX_CHARS`, with the most specific notes kept first.
- Initial checks validate the folder (missing prompts or skills, broken settings blocks, notes for unknown cities). Each run's summary records `agent_setup_fingerprint`.

### Configuring LangGraph

**Graphs.** Two graphs are registered in `langgraph.json`: `step1_sources` and `step2_answers`.
Open them with `uv run langgraph dev`; LangGraph Studio shows every node, sub-graph and
parallel branch. Each graph is a `StateGraph` over `MasterState`
([agents/state.py](src/asics_agent/agents/state.py)), built by `build_sources_graph` and
`build_answers_graph`, using:

- sub-graphs as nodes: discovery, the links agent, one answer agent per section;
- `Send` to fan out per parastatal, and per parastatal × question;
- `interrupt()` for the review pause, with a checkpointer in [runner.py](src/asics_agent/runner.py);
- `stream_mode=["updates", "custom"]` for live progress.

**Run options (`context_schema`).** Both graphs declare
[`RunOptions`](src/asics_agent/run_options.py) as run context: `model`, `effort`,
`web_search_max_uses`, `max_tool_calls` and `memory_max_chars`.

- **Where to set them:** Studio shows them as a form per run. The CLI takes `--model`, `--effort`, `--web-searches` and `--max-tool-calls`. The app has **Advanced options** on the Start page.
- **Where search limits come from:** the `max_uses` in each agent's file under `agent_setup/agents/` (8 by default) sets the limit for its `web_search` and `web_fetch`. `ASICS_FIND_SOURCES_MAX_USES` in `.env` replaces it for both tools in the source finder only, and `--web-searches` or the app's **Advanced options** replace it for every agent in one run. There is no global `.env` setting.
- **Precedence:** a run's `effort`, `web_search_max_uses` and `max_tool_calls` override every agent's own setting. The source finder (`citation-builder`, and UPD's `city-citation-builder`) has its own limit for web searches and web fetches (each), `ASICS_FIND_SOURCES_MAX_USES` in `.env`; unset, it keeps the agent's `max_uses`. A run's `web_search_max_uses` still wins over it, for every agent. A run's `model` applies only to agents that don't name their own.
- **In code:** read them with `current_options()`.

**Agents and their tool loop.** Every model call goes through `call_json(services, "<agent>", …)`
in [llm.py](src/asics_agent/llm.py), which builds the agent from its file in
`agent_setup/agents/` and runs it as a small LangGraph graph:

```
model ──(our tool calls)──▶ tools (ToolNode) ──▶ model ──(final JSON)──▶ end
  ▲ └──(server tools paused the turn)──┘           └─▶ over_limit, after max_tool_calls
```

- **Server tools** (`web_search`, `web_fetch`) run inside the model call.
- **Our tools** run in LangGraph's `ToolNode`, so every call is a visible step in Studio, appears as live progress, and is listed in the Technical Log (and in an answer's Notes as "Looked further with: …").

**Adding a tool:**
1. Write `src/asics_agent/tools/<name>.py` with an `Args` Pydantic model and `register(ClientTool(name=…, args=Args, run=fn))`. `fn(ctx, **args) -> str` gets a `ToolContext` that holds only what that call may see: the run, the allowed URLs, and the Citation Sheet rows.
2. Write `agent_setup/tools/<name>.md`; its body is the description the model sees.
3. List it under an agent's `tools:`. The setup check catches unknown tools, bad options, both `allowed_domains` and `blocked_domains`, and web tools on Step 2 agents.

**Model per agent:** set `model:` in an agent's file; `Services.llm_for()` creates and reuses
one client per model.

### Where the rules are enforced

The original rules are in [docs/source_prompts/phase2_citations_and_answers.md](docs/source_prompts/phase2_citations_and_answers.md).
They're given to the model in [agent_setup/prompts/](agent_setup/prompts/) **and** enforced in code:

| Rule | Enforced by |
|---|---|
| A URL is used only if a tool returned it verbatim, or the team added it | [links/registry.py](src/asics_agent/links/registry.py); `qa_sources` |
| Human accessibility test, including India Code | [links/accessibility.py](src/asics_agent/links/accessibility.py) |
| Authority-score caps | [agents/common.py](src/asics_agent/agents/common.py): unverified sources get 0, non-government domains are capped at 5 |
| **Answers use only the Citation Sheet** | Step 2 agents can't have web tools (setup check); `answer_from_citations` and the `read_citation` / `search_citation_sheet` tools receive only in-use, verified rows; an answer citing any other ID becomes *Human Verification Required*; `qa_answers` re-checks |
| Links proposed by the citation builder were opened | `check_link` runs the same accessibility test during research, and refuses URLs no tool returned |
| Traceable quote | The quote must appear verbatim in the cited row's saved text; `locate_quote` finds its page and heading |
| Status and Notes on every row | `finalize` in `sections/base.py`; `qa_answers` |
| Preserve the workbook | [workbook.py](src/asics_agent/workbook.py) updates rows in place and never overwrites Reviewer or Your Notes columns |

The source prompt's "research an external source when the Citation Sheet is insufficient" is
now done **in Step 1** (the gap-filling pass), so that Step 2 is fully controlled by the
reviewed list.

### Messages: team vs developer

Every `Issue` has an `audience`. **`team`** messages are plain language (*what we found + what
to do*) and appear in the app and on **Needs Attention**. **`developer`** messages go only to
the **Technical Log**.

## Project layout

```
.
├── app.py                          # the research team's app (Streamlit)
├── ui.py  assets/                  # branding: ASICS header, styles, Janaagraha logo
├── Start ASICS.command / .bat      # double-click launchers
├── data/
│   ├── question_banks/Parastatal_ASICS_Question_Bank.xlsx
│   └── cities/ASICS_Cities_and_Parastatals.xlsx   # the city register (team-owned)
├── agent_setup/                    # categories, agents, prompts, skills, team memory (Markdown)
├── agent_setup_page.py             # the app's Agent setup page
├── city_view_page.py               # the app's City files view (read-only)
├── docs/source_prompts/            # the original prompt the rules come from
├── scoring_page.py                 # the app's Step 3 · Score and Scores pages
├── people_page.py                  # Step 3 · People's scoring: upload, preview, save, merge
├── scoring/2027/                   # scoring workbooks: templates, interns' copies, merged, AI, results
├── scripts/  run_pipeline.py  recheck_links.py  create_city_register.py
│             scoring.py  make_scoring_skeleton.py
├── src/asics_agent/
│   ├── agents/
│   │   ├── sources_master.py  answers_master.py  # the two master agents
│   │   ├── initial_checks.py  parastatal_discovery.py  links_builder.py
│   │   ├── sections/           # answer agent per section (base.py; sc.py adds a code check)
│   │   ├── rollup.py  final_qa.py  common.py  state.py
│   ├── links/                  # registry, accessibility, trust, text + quote location, SQLite
│   ├── sources_workbook.py     # the Step 1 → Step 2 handoff
│   ├── workbook.py             # answers workbook, index, checks report
│   ├── cities.py  runner.py  reporting.py  recheck.py  practice.py
│   ├── plan.py                 # one run across cities, categories and steps (Run steps page)
│   ├── agent_setup.py          # reads agent_setup/: agents, prompts, skills, memory
│   ├── categories.py           # reads agent_setup/categories/: each category's settings
│   ├── legacy_names.py         # the one place that reads old names (saved folders, files, settings)
│   ├── tools/                  # our own tools (check_link, read_citation, …)
│   ├── scoring/                # Step 3: template reader, draft generator, phase2 (readiness +
│   │                           # evidence), interns' copies + merge, LibreOffice recalculation,
│   │                           # AI scorer, scores + results, workflow
│   ├── run_options.py          # per-run options (LangGraph context_schema)
│   └── applicability.py  question_bank.py  llm.py  services.py  models.py  config.py  progress.py
└── tests/                      # offline tests (practice mode)
```

## Updating the question bank from the team's workbook

The Parastatal bank is built from the team's methodology workbook. Since 24 Nov 2026 all questions are on its
one sheet `Parastatal Methodology (DNU)` (read with `--methodology-sheet`, split into UPD, SC and DPG by code);
an earlier workbook had one sheet per section (`UPD`, `SC`, `DPG`), which is still the default mode. Columns are
found by header text. The current methodology workbook is in [docs/reference/](docs/reference/) with the
Implementation Note; the scoring templates are in `scoring/2027/templates/`.

**The whole update in one command** (the team's five files: methodology, the three templates, the consolidated
workbook; the folder is only read):

```bash
uv run python scripts/update_methodology.py --from ~/Downloads/updatedFiles --dry-run   # writes nothing
uv run python scripts/update_methodology.py --from ~/Downloads/updatedFiles --stage bank  # archive, rebuild, compare
uv run python scripts/update_methodology.py --from ~/Downloads/updatedFiles --stage report # checks + change report
```

It archives the current bank, templates and consolidated workbook in folders named with the date (`git mv`,
nothing is deleted), rebuilds the bank, compares it with the new templates field by field (it stops if they
disagree), runs the free required-source checks and writes `docs/QUESTION_BANK_CHANGES_<date>.md`. The builder
prints a warning with the number of field differences when the workbook also holds stale `UPD`/`SC`/`DPG` sheets
next to the methodology sheet. Builder alone:

```bash
uv run python scripts/build_question_bank.py docs/reference/Parastatal_Questions_Methodology_NC24112026.xlsx --methodology-sheet "Parastatal Methodology (DNU)" --dry-run
uv run python scripts/build_question_bank.py docs/reference/Bengaluru_Parastatal_Pilot_NC19102026_1.xlsx --dry-run   # earlier workbook, section sheets
```

It prints what was added, removed, or changed (text, max score, applicability, tag), anything it
did not understand, the question x parastatal-type table, and every difference from the
templates' `Question_Index` and, field by field, from the templates' question sheets. The previous bank is
moved to `data/question_banks/archive/<date>/`. When a scoring template changes, the first Step 3 (and the next
merge of people's files) keeps the old AI and merged files in an `archive/<date>_earlier_template/` folder and starts new
ones; a question that changed shows as "question changed" on the Compare page.
Every bank has a **version** (`<source>@<date>#<hash>`, on its "Bank Info" sheet); Step 2 records
it in `run_summary.json` and Step 3 beside the AI workbook, and the City files page says when a
file was made with another bank. A question code can be reused for a different question: old
answers are never remapped, they are flagged. Who a question applies to is read from the
Applicability text with [data/applicability_rules.yaml](data/applicability_rules.yaml).

## Comparing people's scores with the AI's

```bash
uv run python scripts/compare_human_ai.py FILLED_UPD.xlsx FILLED_SC.xlsx FILLED_DPG.xlsx
```

Reads the filled scoring templates (sheet name = question code; columns by header, so renamed,
reordered or extra columns are fine) and writes one workbook per city to `scoring/2027/compare/`:
`Compare` (one row per unit and question: both scores, difference, an exact-match "Agrees?",
inputs and sources side by side, the AI's class and confidence, a status), `Summary` (agreement
by section, AI class and parastatal type; a percentage shows only from 20 compared rows,
`--min-rows`) and `Review list` (unknown parastatals or questions). The design for storing all
of this is in [docs/DB_DESIGN.md](docs/DB_DESIGN.md).

## Adding a new section (e.g. a new pillar in the question bank)

A **section** is a part of the question bank, identified by the prefix of its question IDs
(UPD, DPG, SC). This is different from an ASICS **category** such as ULG or Parastatal,
which is a whole assessment area with its own memory folder.

1. Add the questions to the question bank under a section header ending in the code, e.g. `(ELPR)`.
2. Add `agent_setup/skills/sections/elpr.md`:

   ```markdown
   ---
   name: ELPR
   title: Empowered & Legitimate Political Representation
   evidence_hints: board members elected councillors nominated chairperson notification
   ---
   - Board composition: name the section of the Act that sets out membership and say how
     many members are elected representatives.
   ```

Step 2 then gets an `answer_ELPR` agent automatically, and its questions are answered with
that guidance. Step 1 needs no change. Python is needed only for code-level checks:

| Need | How |
|---|---|
| Section instructions | the body of `skills/sections/<code>.md` |
| Better passage selection from long Acts or PDFs | `evidence_hints` in its settings block |
| Check or adjust each answer in code | a module in `src/asics_agent/agents/sections/` calling `register(SectionSpec(code="ELPR", postprocess=fn))`. See `require_figures` in [sc.py](src/asics_agent/agents/sections/sc.py) |
| A completely different workflow | `SectionSpec(build=fn)`, which receives an `AnswerTask` whose `citation_sources` are the only sources it may use |

## Categories (ULG, Parastatal and new ones)

A city is assessed in each **category**. There are two today:

- **ULG** (Urban Local Government): its own set of questions, grouped into sections (UPD today;
  SC and DPG are coming). Each ULG question is answered **once per city**.
- **Parastatal**: questions grouped into sections UPD, SC and DPG. Each applicable question is
  answered separately for **every parastatal** in the city. The parastatals differ between
  cities; the question sets and question codes are the same in every city.

UPD, SC and DPG are **sections** inside a category, not categories.

Every category runs the same Steps 1, 2 and 3 with the same code. What differs is
configuration: one settings file per category in `agent_setup/categories/`, read by
[categories.py](src/asics_agent/categories.py). The app's sidebar lists every file there, and
`scripts/run_pipeline.py --category ulg` runs one from the command line.

```yaml
---
name: ulg                       # file name and folder name
title: ULG                      # shown in the app
scoring_code: UPD               # scoring workbook prefix (UPD_SUMMARY_RAW…) and file names
unit: ulg                       # what is assessed in each city (see below)
question_bank: scoring/2027/templates/ASICS_2027_UPD_Scoring_Workbook_v2.xlsx
question_bank_sheet: "UPD Questions_290926 "  # optional: which sheet
question_columns:               # optional: our column name -> the bank's own column name
  City-Systems Pillar: ASICS 2027_Report_Q No
  Tag: MQ_SQ
  Score / Max Score: Max Score
outputs: ULG                    # its folder inside outputs/: outputs/ULG/cities/<City>/
scoring_workbook: scoring/2027/templates/ASICS_2027_UPD_Scoring_Workbook_v2.xlsx
shared_rules: shared-rules-city # prompts/<name>.md: the rules every agent of this category gets
steps:                          # which agent does each job (agents/<name>.md)
  1: {profile: city-profiler, sources: city-citation-builder, assess: source-assessor}
  2: {answer: city-answer-writer}
  3: {score: question-scorer}
---
What the category assesses, in plain words.
```

**The unit** is what is assessed in each city:

| `unit` | Step 1 | Scoring workbook rows |
|---|---|---|
| `parastatal` | the agent **discovers** the parastatals (`discover` job), the team reviews them, then each is profiled | one per city and agency (`Bengaluru – BWSSB`) |
| `ulg` | no discovery: the unit is the **ULG** (the city's urban local government, from the city register, ID `ULG`), profiled the same way | one per city |

**The jobs** each step needs, and their default agents (any job not listed in `steps` uses the
default): Step 1 `discover` (parastatal-discovery, only for `unit: parastatal`), `profile`
(website-profiler), `sources` (citation-builder), `assess` (source-assessor); Step 2 `answer`
(answer-writer); Step 3 `score` (question-scorer); checks `bank_review`
(question-bank-reviewer). Giving a category its own agent for a job is how its research is
changed, e.g. ULG's `city-citation-builder` looks for state planning Acts and master plans,
not parastatal budgets. An agent's file names its prompt, skills, tools and model, as usual.

**Section guidance** for a category goes in `skills/sections/<category>/<code>.md` (e.g.
`skills/sections/ulg/upd.md`); without one, the shared `skills/sections/<code>.md` is used.

**Kept apart per category:** city folders (Sources workbooks, answers, evidence), answers files
(`ASICS_<Title>_<City>_Phase2.xlsx`), practice runs, team memory
(`memory/categories/<name>/`), and Step 3's AI copy (`scoring/2027/ai/<CODE>_ai.xlsx`). **Shared:**
the city register, the agents and prompts the categories choose to share, and the results
workbook, which shows every category side by side.

**Work saved under the old names still loads.** Before the rename, categories had another name
and the ULG category was called UPD. `src/asics_agent/legacy_names.py` is the one place that reads
the old names (an `outputs/UPD/` folder, `ASICS_UPD_*` answers files, the old memory folder, the old
environment variable and command-line option, the old unit value); everything is written with
the new names. To finish moving an old `outputs/UPD/` folder, run `scripts/tidy_outputs.py`.

Parastatal's file names exactly what ran before this was configurable (same question bank,
agents and rules), so nothing about how it researches changed. Its files are in
`outputs/Parastatal/`.

### Adding a category (e.g. Mobility)

1. **Question bank.** Put it in `data/question_banks/` (or point at a sheet of another
   workbook). It needs a question ID, question, MQ/SQ tag, max score, assessment level and
   detailed methodology; map its column names with `question_columns`. Applicability and
   evidence columns are optional (without Applicability, every question applies).
2. **Settings file.** Copy `agent_setup/categories/ulg.md` (one unit per city) or `parastatal.md`
   (one unit per agency) to `agent_setup/categories/mobility.md` and edit it.
3. **Agents and prompts.** Start with the shared ones. When the research differs, copy an agent
   and its prompt (e.g. `agents/city-citation-builder.md` and `prompts/find-city-sources.md`),
   rewrite the prompt for the category, and name the new agent in `steps`. Keep the prompt's
   first line (`TASK: …`) and its JSON keys: the code reads them.
4. **Memory.** Add the category on the **Agent setup** page (or a folder
   `agent_setup/memory/categories/mobility/`).
5. **Scoring workbook.** See [Scoring a new category](#scoring-a-new-category), then set
   `scoring_workbook`.
6. **Check it.** Choose the category in the app, run **Question bank check** (free), then a
   practice Step 1. `uv run pytest` includes a test that every category's settings are complete.

## Scoring a new category

1. Put the experts' workbook in `scoring/2027/templates/`, following the UPD layout: sheets
   named by question code with the code in B1; details above the header row; the row above
   the header says what to enter ("SELECT YES / NO", "ENTER A WHOLE NUMBER", "DO NOT ALTER
   FORMULA"…); a header row starting with **City**; the columns **Points (Auto-generate)**
   and **SCORER COMMENTS**; and a `<CODE>_SUMMARY_RAW` sheet with an
   `<CODE>_OVERALL_SCORE` row. ([scoring/template.py](src/asics_agent/scoring/template.py)
   reads it.) If only a methodology sheet exists, `scripts/make_scoring_skeleton.py` drafts one.
2. Add the category and file name to the **Categories** sheet of the assignments workbook.
3. Press **Check workbooks**. No code changes are needed for people's scoring: assignment,
   merge and results work the same for every category.
4. AI scoring (Step 3) uses the category's own Steps 1 and 2, so the category needs a
   settings file in `agent_setup/categories/` with `scoring_workbook` set (it then doesn't need
   to be on the Categories sheet). The workbook's row labels must be the city (`unit:
   ulg`) or `City – Agency ID` (`unit: parastatal`).
   [scoring/phase2.py](src/asics_agent/scoring/phase2.py) decides whether a city is ready and
   loads its evidence.

## Models, effort and cost

- **Ceiling: Claude Sonnet 5.5.** Only `claude-sonnet-5-5`, `claude-sonnet-5` and
  `claude-haiku-5-5` may run ([services.py](src/asics_agent/services.py), `ALLOWED_MODELS`).
  Any other model, whether in `.env`, an agent file, a run's options or `--model`, is
  refused with a plain message, and **Agent setup → Setup check** flags it.
- **Defaults:** `ASICS_MODEL=claude-sonnet-5-5`, `ASICS_EFFORT=medium`. Every agent file also
  names its model and effort (`model:`, `effort:`), which take precedence over `.env`; a run's
  options (Advanced options in the app, `--model` / `--effort` on the command line) override
  both for that run.
- **Refusal fallback:** on Sonnet 5.5 a declined request is retried on Sonnet 5 (never higher).
  Haiku 5.5 has no fallback, so none is sent.
- **Prompt caching** is on for every call: the agent's instructions are cached across calls,
  and each turn of a tool loop reads the earlier turns from the cache at a tenth of the price.
- **Cost:** both command-line scripts print the tokens, web searches and cost of the run, by
  agent and model, and save them in `outputs/_app/usage/`. Web searches cost $10 per 1,000 on
  top of tokens, and each search brings back roughly 50,000 tokens of results.

### What runs cost (Costs page)

- **Every run records its cost:** each paid run (Steps 1, 2 and 3, from the app or the
  command line) saves what it cost in `outputs/_app/usage/`. The cost is worked out from the
  tokens, cache use and web searches each call used and the model's price. Practice runs and
  checks cost nothing and aren't recorded.
- **Costs page:** under **Results → Costs** you'll find every run with its cost and cost per
  unit of work (per agency for Step 1, per answer for Step 2, per row for Step 3), the totals,
  and a breakdown by agent and model. A finished run also shows its own cost on its results
  screen.
- **Before every paid run, a popup** shows the estimated cost and asks "Are you sure you
  want to proceed?". The run starts only on **Yes, start**.
  - **How it estimates:** the work planned (agencies, answers or rows, from the city's
    Sources workbook and question bank) × the cost per unit of the last run of the same step
    and category.
  - **First run:** with no earlier run to go by, it uses starting figures measured on
    Bengaluru (`DEFAULT_RATES` in [costs.py](src/asics_agent/costs.py)) and says so.

### Step 2 runs as batches (half price)

Step 2 sends its model calls through Anthropic's **Message Batches API**, which costs half
as much. All the answers for a city start together and their calls go out as one batch;
answers that look further into a citation (read_citation) send their next turn in the next
batch. A batch usually finishes within minutes, sometimes up to an hour (the API allows 24
hours), so Step 2 takes longer but nothing changes in what it produces. Anything a batch
can't complete, or a request the safety classifier declines, is sent again as an ordinary
call. The cost lines show batch calls as "claude-sonnet-5-5 (batch)", charged at half.
A round with 5 calls or fewer (`ASICS_STEP2_BATCH_LIVE_UP_TO`) is sent live instead: the
last rounds are usually one or two answers still reading their citations, and a batch
would make the whole city wait minutes per round for them.
To answer live instead (e.g. for a quick check of one question), set
`ASICS_STEP2_BATCH=false` in `.env`. Practice runs never use batches.

### Keeping Step 1 (finding sources) cheap

Step 1 is the expensive step: it searches the web. It is kept down by:

- **Search limits:** the citation builders make at most 5 web searches and 5 fetches per call,
  agency discovery and the profilers 8 each (the agent files' `max_uses`). Each fetched page
  is cut to 10,000 tokens (`max_content_tokens`).
- **Allowed domains only:** the citation builders' searches and fetches only reach `gov.in`,
  `nic.in`, `prsindia.org` and the agency's own official domain, the same allow-list the
  Citation Sheet uses, so no searches are spent on pages that could never be cited.
- **No link checks by the agent:** the code tests every link afterwards anyway (the Citation
  Sheet's human-accessibility test), so the agent no longer spends tool calls on it.
- **Shared state laws once per city:** the city government's Act, the Town and Country
  Planning Act and other laws every parastatal shares are searched for once, before the
  parastatals, and saved as "All parastatals" rows that every parastatal's answers can use.
- **Repeat runs build on the last one:** when the city already has a Sources workbook, the
  agencies and their websites are kept (no new discovery or profiling), existing links are
  re-tested, and only questions with no verified source are searched for. Tick **Full refresh**
  (Run steps page, or Advanced options) or use `--full-refresh` to search everything again.
- **Source assessor reads 15,000 characters** of each page, the parts most relevant to the
  claimed use (`ASICS_ASSESS_EVIDENCE_CHARS`). On 24 Bengaluru sources this matched reading
  60,000 at under half the cost. Haiku 5.5 was also tried and rejected sources Sonnet accepts,
  so the assessor stays on Sonnet 5.5.

### Clean test run of Step 1 (to measure what the app finds on its own)

A normal Step 1 starts from the city's Sources workbook: the team's rows, human-verified rows, shared laws and the
pages saved by hand in `evidence/manual`. A **clean test run** ignores all of that and runs in a scratch folder,
so your real files are not touched and the page cache is new. Do it for Bengaluru like this:

1. **Close the portal.** Go to the black window (Terminal) that `Start ASICS.command` opened and press `Ctrl` + `C`,
   then close the window. If the portal was started another way, close its browser tab and stop that program.
2. **Open a new Terminal window** (Spotlight: type `Terminal`, press Enter).
3. **Go to the project folder:** type `cd ` (with a space), drag the `asics` folder into the window, press Enter.
4. **Make the scratch folder:** `mkdir -p ~/asics_clean_run`
5. **Start the portal with the scratch folder** (one line):
   `ASICS_OUTPUTS_DIR="$HOME/asics_clean_run" uv run streamlit run app.py`
   A value typed like this wins over `.env`. The browser opens. Keep this Terminal window open.
6. **Check that you are in the scratch folder.** Open **City files** in the sidebar: it must show no Bengaluru
   workbook yet, and the Costs page must be empty. If you see your real files, go back to step 1.
7. Open **Step 1 · Find sources**, choose the **Parastatal** category and the city **Bengaluru**.
8. Open **More options** and tick **Clean test run: ignore the team's links and saved copies**.
9. Press **Start Step 1** (confirm the cost message if one appears). Step 1 takes about 20 minutes. A review screen of the parastatals
   appears; press **Continue** (or untick agencies you do not want researched).
10. **Read the check.** On the finished run, the Bengaluru line shows **Rows found by your team: 0**. Anything other
    than 0 means the run was not clean: do not use its numbers. The same count is in the workbook's **Run Info**
    sheet and in `sources_summary.json` (`team_rows`).
11. **Read the report.** Open **Eval** in the sidebar, open **Step 1 by city only** and press **Show Step 1 by city**.
    (Or in Terminal: `ASICS_OUTPUTS_DIR="$HOME/asics_clean_run" uv run python scripts/eval_report.py --step1-only`.)
    Only Bengaluru (DEV) has numbers: Bhubaneswar (TEST) needs its own clean run.
12. **Go back to normal.** Press `Ctrl` + `C` in the Terminal window, close it, and open the portal again with
    `Start ASICS.command` as usual. Without the `ASICS_OUTPUTS_DIR=` part it uses the real `outputs` folder.
    The scratch folder `~/asics_clean_run` can be kept (it holds the run and its cost record) or deleted.

Notes:
- The register of cities and parastatals (`data/cities/ASICS_Cities_and_Parastatals.xlsx`) is still read: it lists the
  agencies and their websites. It is not a Citation Sheet link, so a clean run still uses it.
- `data/eval_expected_sites.yaml` (the right domain of each agency) is for the Eval report only. Step 1 never reads it.
- On the command line: `uv run python scripts/run_pipeline.py --step sources --city Bengaluru --ignore-team-links` (with the
  same `ASICS_OUTPUTS_DIR=...` in front).
- If the city already has a Sources workbook in the folder in use, the clean run replaces it (the old one is copied to
  `history/`) and shows a warning. That is why you use a scratch folder.
- Cost and time: the Bengaluru Step 1 runs on record cost US$5.5 to 7.2 and took 17 to 19 minutes (`outputs/_app/usage/`,
  Costs page). A clean run searches everything, so expect the top of that range or a little more. There is no
  setting that caps the cost of a whole run; `scan_reading_budget_usd` (default 3) only limits the money spent on
  reading scanned PDFs. The cost message before the run starts (when one appears) shows the app's own estimate.

## Other common changes

- **Look and branding:**
  - Colours and font are in `.streamlit/config.toml` (`[theme]`). The ink colour comes from the Janaagraha logo; set `primaryColor` and `linkColor` to official brand colours if you have them.
  - The logo is `assets/janaagraha-logo.svg`.
  - The ASICS page header and the small shared styles are in [ui.py](ui.py).

- **New city:** the team adds a row to the city register.
- **New parastatal type:** add one entry to `PARASTATAL_TYPES` in [parastatal_types.py](src/asics_agent/parastatal_types.py) and, if questions apply to it only, a rule in [data/applicability_rules.yaml](data/applicability_rules.yaml). Old type names in saved files are read by the same module.
- **Website scoring:** the weights and bands are at the top of [links/trust.py](src/asics_agent/links/trust.py).
- **Prompts, skills, agents:** `agent_setup/` (see [agent_setup/README.md](agent_setup/README.md)). Each category's `shared_rules` prompt goes to every one of its agents (`prompts/shared-rules.md` for Parastatal).
- **Settings:** `.env`; see `.env.example`.

## Limitations

- **The accessibility test uses plain HTTP requests.** JavaScript-only pages end up as *Human Verification Required*.
- **Backlinks come from government pages the agent fetched during research,** not from a full web-wide backlink index. Official social handles are matched only when a government page links to the same handle.
- **Time limits:** each web page download is limited to 60 seconds and 30 MB (`links/accessibility.py`), each Claude call to `ASICS_LLM_CALL_TIMEOUT` seconds (default 900), and each wait for the next piece of a Claude reply to `ASICS_API_READ_TIMEOUT` seconds (default 300; a stalled or dropped connection is retried twice, then fails only that parastatal). These exist because httpx's timeout applies per network read, so a slowly trickling server once froze a whole run. Live progress comes from `progress.report()` through LangGraph's `custom` stream mode.
- **A run in progress lives in the app's memory.** Closing the black window mid-run loses that run, but files already written are kept.
- **Sheet names:** Excel limits them to 31 characters, so long city names get "Scoring - &lt;City&gt;".
- **Question bank data issues** (e.g. UPD 1a and 1b score out of 10 but have a max of 5) show up in **Needs Attention**.

## Development

```bash
uv run pytest
```

```bash
uv run ruff check .
```

```bash
uv run ruff format .
```
