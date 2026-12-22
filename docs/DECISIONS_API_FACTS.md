# Gemini Decisions API: what we rely on, and how well each fact is checked

Read on 22 Dec 2026 from Google's own pages (not from the blog post):

* AI Studio: https://aistudio.google.com/docs/decisions-api (the page that `ai.google.dev/gemini-api/docs/decisions` redirects to).
  It is 48,285 characters; the first 39,941 were read word for word, the rest only as a summary made by the fetch tool.
* Google Cloud: https://docs.cloud.google.com/gemini/platform/models/capabilities/decisions, with its developer guide
  and its "Gemini Decision 2" model page (all three linked from the overview). None shows a last-updated date.

The pages were read through a fetch helper, so a quote is the helper's report of the page, not a copy of it.
**Verified** = seen on a Google page. **Unverified** = not on any page read; it comes only from the blog post or from us.
The Cloud page describes the same API on Vertex AI (`aiplatform.googleapis.com`, Bearer token, a project); we use the AI Studio
form (`generativelanguage.googleapis.com`, an API key). The API is in **Preview** (Cloud page).

## Request and answer

| Fact | Status | Where |
|---|---|---|
| `POST https://generativelanguage.googleapis.com/v1beta/decisions` | Verified | AI Studio, word for word |
| Auth header `x-goog-api-key` (not `Authorization`), `Content-Type: application/json` | Verified | AI Studio, word for word |
| Body fields `model`, `input`, `questions`; per question `type`, `instructions`, `criteria` | Verified | AI Studio; Cloud |
| `input` is a string, a block or a list of blocks | Verified | AI Studio |
| Question keys: 1 to 64 characters, `^[A-Za-z0-9_-]+$` | Verified | Cloud (so "UPD 1a" must become "UPD_1a") |
| Types `noul`, `choice`, `score`; `noul` is yes/no | Verified | both |
| `noul` criteria: optional `true_description`, `false_description` | Verified | AI Studio example; Cloud table says "optional" |
| Answer for `noul`: `{"type": "noul", "noul": p(yes), "confidence": c}`; there is NO field called `probability` | Verified | both |
| For `noul`, confidence = max(p, 1 - p) (0.5 to 1.0): it is derived from the probability, not a second opinion | Verified | Cloud; AI Studio |
| Questions in one call cannot see each other | **Unverified** | not on either page read |

## Models

| Fact | Status |
|---|---|
| `gemini-decision-2` exists (Preview) | Verified (Cloud) |
| `gemini-decision-1` exists | Verified (AI Studio; its page not opened) |
| decision-1 `noul` probability is limited to 0.01 to 0.99; decision-2 covers 0 to 1; "recalibrate thresholds when switching" | Verified (AI Studio, word for word) |
| decision-2 `score` confidence is spread-aware (0 to 1); decision-1 it is the largest probability | Verified (AI Studio) |
| Release dates 11 Nov and 15 Dec 2026 | **Unverified** (no date on any page) |

We use `gemini-decision-2` only (your decision), so thresholds are never mixed with decision-1.

## Limits, price, caching

| Fact | Status | Note |
|---|---|---|
| 1 to 1,000 questions per call | Verified (Cloud) | the AI Studio part that holds it was only summarised |
| Input limit 262,144 tokens; page and questions are billed together | Verified (Cloud model table) | the word "shared" is our wording; the page says input and all questions are billed together |
| Output tokens are 0 and not billed; only input tokens are billed | Verified | both |
| **$0.10 per million input tokens**, gemini-decision-2 | **Partly verified** (read 22 Dec 2026, via a page summary, not word for word) | The two Decisions docs pages give no rate; they say "Only input tokens are billed; see Pricing" and link to `/docs/pricing#gemini-decision-2`. The pricing pages say: AI Studio https://aistudio.google.com/docs/pricing (`ai.google.dev/gemini-api/docs/pricing` redirects there): paid tier "$0.10" per 1M tokens, free tier "Free of charge", output "Not applicable (0 output tokens)", context caching "Not available". Vertex https://cloud.google.com/vertex-ai/generative-ai/pricing: row "Gemini Decision 2 (Preview)", input, Global $0.10 (non-global $0.11); a second table (probably Priority) shows $0.18 / $0.198; footnotes "Input tokens include both the content and the questions sent in the request" and "Long context: No premium. The price is flat up to 256K tokens." Re-check the live table before relying on it. |
| gemini-decision-1 price | **Unverified** | Only the AI Studio summary lists "Gemini Decision 1 (Standard)" at $0.10 input; the Vertex page gave no Decision 1 row in the part read. We do not use decision-1. |
| Batch API not supported for either model | Verified (AI Studio pricing summary) | matches the Cloud page |
| No context caching, no batch (also no Provisioned Throughput, no deferred tier) | Verified (Cloud) | the AI Studio text read says nothing either way |
| PDF and image tokens are cached in memory for up to 24 hours | Verified (Cloud) | text-only requests are not affected |
| Numeric rate limits | **Unverified** | the pages link to a rate-limit page that was NOT opened |
| Errors: 400 invalid argument, 403 permission, 404 not found, 429 resource exhausted; a blocked input is HTTP 200 with `prompt_feedback.block_reason` and no answers | Verified (Cloud) | the client retries 429 and 5xx, never 400 |

## Usage in the reply

Verified (both pages): `usage` has `total_input_tokens`, `total_output_tokens` (0), `total_tokens` and `input_tokens_by_modality`
(a list of `{modality, tokens}`). The client bills from `total_input_tokens` and, if it is missing, from its own estimate (marked "estimated").

## Python SDK (we do not use it; raw HTTPS is enough because the REST fields are clear)

| Fact | Status |
|---|---|
| Package `google-genai` version 3.2 or later | Verified (AI Studio; Cloud also says 3.2.0) |
| `genai.Client(http_options={"api_version": "v1beta"})` for AI Studio | Verified (AI Studio). The Cloud page uses `genai.Client(enterprise=True, project=..., location=...)` instead. |
| `client.decisions.create(model=..., input=..., questions={...})`; answers read as `result.answers[key].noul` and `.confidence` | Verified as examples; no formal signature is on the pages |

## Input blocks (not used yet: text only in steps 1 to 3)

| Fact | Status |
|---|---|
| Block types text, image, audio, video, document; a PDF is a `document` with `mime_type: application/pdf` | Verified |
| Media blocks take `data` (base64), a `uri`, or an https URL; `mime_type` is required (a generic octet-stream type is refused) | Verified |
| Limits: 100 MB a request, 50 MB for PDFs, 100 media URIs | Verified (AI Studio, Cloud) |
| Optional `resolution` on a document; `ultra_high` is for images only | Verified. Whether `high` is allowed for a PDF is **unverified** (AI Studio shows `low` and `medium` word for word, the summary says `high`; default `medium`). |
| The exact field name of a text block inside a list | **Unverified**. We send `input` as one string, which the pages document. |
| "Text blocks should end with a newline" | **Partly**: the pages say adjacent text blocks are joined with NO separator, so add your own space or newline. `build_input` ends the string with one. |

## What could not be verified

1. The price ($0.10 per million): not on the Decisions pages; on the pricing pages it was read only through a summary (see the table above).
2. The two release dates.
3. "Questions in one call cannot see each other."
4. Rate limits.
5. Whether the AI Studio key we hold can call `gemini-decision-2` (only a real call shows that; none has been made).
6. Whether the model reads Kannada well (the pages do not say; the offline test must).

## What this means for the keep rule

Because the confidence of a yes/no question is max(p, 1 - p), a high confidence can mean a confident NO. The keep rule is therefore
`p_yes >= P` (and `confidence >= C`, which only matters for P below 0.5). `Answer.says_yes(p_min, c_min)` does exactly that.
