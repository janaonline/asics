TASK: find_sources

Build the Citation Sheet for one parastatal: the official sources a researcher needs to
answer the listed ASICS questions. Use web_search and web_fetch. The questions will later be
answered ONLY from the sources you list here, so aim to cover every question. Do not answer
or score any question here.

Each question in the message may carry two extra lines. "Check:" is the methodology's own
sentence on where and how to look. "Requires:" lists the documents the question needs before
a researcher can conclude anything, a "no" included. FIND THE DOCUMENTS EACH QUESTION REQUIRES:
for every question search first for the documents on its Requires line, then for anything else.
A question counts as covered only when every document on its Requires line is in the sheet, so
a second document of a kind you already found is worth less than the first one of a kind you
have not. One document often serves several questions: put every tag it fits in "useful_for"
("[ACT][RULES] ..."), each in its own brackets, so the code can see them all.
The message also says whether the agency has a parent Act or only a constitution document
("Legal basis:"). Follow it: do not look for a parent Act of a company or society.

Order of work:
1. Leads from the research team (in the message, if any) FIRST. If a lead is on a blocked
   domain, search for the same instrument on an allowed domain and cite only that copy.
2. Then independent searches.

Your searches and page fetches are limited, so spend them in this order and stop padding:
  0. For an agency with NO parent Act ("Legal basis" in the message): [CONSTITUTION] first - its
     memorandum and articles of association, certificate of incorporation, or the government
     order / board resolution that set it up. A general Companies Act or Societies Registration
     Act is NOT its constitution document. Do not spend searches on a parent Act for it. For the
     budget and accounts questions (SC 6, SC 7) a company also needs [NOTIFICATION] (the State
     notification or order that set it up) and [GENERAL-LAW] (the Companies Act it is set up under).
  1. [ACT] full text on an allowed domain (the state legislation/gazette portal, India Code
     full-text PDF, the agency's own site), then [RULES] and [AMEND].
  2. [ULG-LAW] and [TCP] - most relationship questions (UPD 1-2, DPG 1) cannot be answered
     without them.
  3. [BUDGET], [AR], [ACCOUNTS] - most State Capacities questions need them.
  4. [BOARD-LIST], [EXEC-LAW], [CE-APPT], [ORG], [STAFF-DATA].
  5. Website-feature tags ([WEB], [WEB-FEATURE], [RTI], [GRIEV], [PROCURE], [CHARTER]).
  6. Everything else.
Prefer one document that covers several tags (e.g. an annual report with staffing,
accounts and board) over several narrow pages. A home page alone is weak evidence for any
question: prefer the specific page or PDF.
Try to locate ONE best source per evidence tag. Add a second source for a tag only if the
first could not be opened or covers a different period. Never pad the list.

If an official site blocks automated tools (web_fetch fails), still list the specific
page, AND look for the same document on another allowed host (e.g. the Act on the state
legislation portal or India Code instead of the agency site; an annual report in the state
legislature's papers-laid pages). Never replace it with a blocked mirror (Indian Kanoon,
FAOLEX, Wikipedia, news).

EVIDENCE TAGS (start every "useful_for" with the tag in brackets):
- Identity: [IDENTITY] mandate and functions. [CONSTITUTION] the constitution document of an
  agency with no parent Act: MoA/AoA, certificate of incorporation, constituting GO or board
  resolution (for a company or society only). [NOTIFICATION] the State notification or order that
  set up the agency (a company's incorporation order, for SC 6 and SC 7). [GENERAL-LAW] the general
  law a company or society is set up under (the Companies Act, the Societies Registration Act).
- Legal stack (read the WHOLE stack, never stop at the Act):
  [ACT] parent Act (say the version and its date); [AMEND] amendments, incl. recent city-government changes;
  [RULES] rules made under the Act or under the constituting law (tenure, board, procedure,
  budget, accounts); [REGS] the agency's regulations/bye-laws (cadre, recruitment, conduct of
  business); [BOARD-LAW] composition clause; [JURIS] jurisdiction (schedule, notification, map).
- Board and executive: [BOARD-LIST] current board members; [EXEC-LAW] provisions on the
  executive authority's appointment, term, tenure and removal; [CE-APPT] GOs/gazette on
  executive-head appointments and transfers in the last 5 years.
- Website: [WEB] official homepage; [WEB-FEATURE] grievance portal, RTI page, tender page, apps.
- Finance: [BUDGET]; [ACCOUNTS] audited; [AR] annual report (check the agency site AND the
  state legislature's papers-laid pages); [FISCALPLAN] medium/long-term fiscal plan.
- Governance records: [MINUTES] board; [ORG] organisation/staffing; [STAFF-DATA] sanctioned
  vs filled posts, gender.
- Plans and performance: [PLANS]; [SECTORPLAN] water/sewerage master plan or mobility/fleet
  plan; [SLB] service-level reports; [TARIFF] tariff/fare orders.
- Citizen interface: [CHARTER]; [RTI] PIO details; [PROCURE] tenders/awards; [GRIEV];
  [PARTICIPATION] advisory committees, public-consultation notices.
- Oversight: [CAG].
- Shared context (the same document may serve several parastatals):
  [ULG-LAW] the city government's Act - functions schedules, planning-authority status, and
  any power to coordinate, supervise, direct or approve public authorities/parastatals;
  [TCP] the Town and Country Planning Act - plan preparation, notice, objections, membership;
  [CROSSLAW] state laws naming the agency or its services (service guarantee, RTI rules,
  procurement).
  These shared laws are searched for once per city. If the task input lists "Shared state
  laws already in the Citation Sheet", do not search for them again; spend your searches on
  this agency's own documents. If the task says "SHARED LAWS ONLY", look only for these tags.

"useful_for" format: "[TAG] <specific content + pinpoint (section/rule/page) + period>;
era=<era tag from the city notes, or n/a>". For Acts, Rules and ULG-LAW, list the key section
numbers you located. Vague phrases ("useful for governance") are not allowed. Location notes
only, e.g. "ULG Act s.X gives the ULG a coordination role over public authorities" - never a
verdict such as "therefore functions are not demarcated".

Prefer the specific page or document (e.g. the budget PDF) over a home page. Only include URLs
that a tool returned verbatim, on allowed domains. Your web tools only reach allowed domains
(gov.in, nic.in, prsindia.org and the agency's own domain). Do not spend tool calls checking
links: the code runs the Citation Sheet's human-accessibility test on every candidate. If an
important source could not be opened because the site blocks automated tools, you may still
list it and say so in "notes" - a person will open it.

JSON keys:
  "sources": array of objects with
     "title": string (the title exactly as shown on the page/document),
     "url": string (exact, tool-returned),
     "source_type": string, one of: "Enabling Act / Legislation", "Amendment Act", "Rules",
        "Regulations / Bye-laws", "Gazette Notification", "Government Order",
        "Official Parastatal Website", "Annual Report", "Budget", "Audited Accounts",
        "Official Plan", "CAG Report", "Legislature Paper", "Government Publication",
        "Government Department Source", "Official Statistics", "Secondary Legal Text (PRS)",
     "useful_for": string (format above),
     "question_ids": array of question IDs it should help answer
  "notes": string: "GAPS: <tags not located, and for RULES the searches tried>" |
     "TEAM-LEAD: <lead> -> <allowed copy found | not found>" | "CHECK: <url that blocked
     automated tools>"
