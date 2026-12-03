"""Typing the links the keyword lists could not read: a menu in another script, a "Download" link.

After a page is fetched its title and first lines are known, and `pages.classify` already uses the title and
the first heading. What is still untyped (mostly native-script pages) goes in ONE small batch for the
cheapest allowed model (claude-haiku-5-5), which names the page types from `data/priority_pages.yaml` that
the page belongs to. This module builds the batch and the exact request (so a person can look at it first),
applies an answer, and makes the call only when `classify_batch` is invoked. It never changes a page's
status, copy or completeness: it only adds page types, marked `via = "model"`.
"""

import json
import re
from dataclasses import dataclass
from pathlib import Path

from asics_agent.crawl import pages
from asics_agent.crawl.crawler import _read_text
from asics_agent.crawl.state import DONE, CrawlState

MODEL = "claude-haiku-5-5"
LINES = (
    400  # characters of the page's own content (menus and navigation removed) sent with its title
)

SYSTEM = (
    "You classify pages of an Indian government agency's website. For each numbered page you get its link "
    "text, title and the start of its own content, with menus and navigation already removed (they may be in Hindi, Kannada, Odia, Gujarati, Marathi or English). Name "
    "which of the listed page types the page belongs to, using only the codes given. A page may have "
    "several types or none. Do not guess from the agency's name. Reply with JSON only: "
    '{"results":[{"id":1,"types":["code",...]}]}'
)


@dataclass
class Item:
    id: int
    key: str
    url: str
    anchor: str
    title: str
    first_lines: str


def content_of(p) -> str:
    """A page's own content with the menu and navigation stripped: from its saved HTML (<main>/<article>, no
    <nav>, header, footer, sidebar), or, for a document, the first lines of its text after the [page] marks."""
    snap = p.snapshot_path or ""
    if snap.endswith(".html"):
        try:
            html = Path(snap).read_text(encoding="utf-8", errors="replace")
        except OSError:
            html = ""
        if body := pages.main_text(html, LINES):
            return body
    text = _read_text(p.content_path) if p.content_path else ""
    return re.sub(
        r"\s+",
        " ",
        " ".join(ln for ln in text.splitlines() if ln.strip() and not ln.startswith("[page")),
    )


def candidates(db: CrawlState) -> list[Item]:
    """The pages read from a non-English link that no keyword typed, after fetching."""
    out = []
    for p in db.pages("status=? AND non_english=1 AND page_types='' AND link_types=''", (DONE,)):
        out.append(
            Item(len(out) + 1, p.key, p.url, p.anchor[:80], p.title[:120], content_of(p)[:LINES])
        )
    return out


def _types_text(rules: pages.Rules) -> str:
    return "\n".join(f"- {t.code}: {t.label}" for t in rules.types)


def user_message(items: list[Item], rules: pages.Rules | None = None) -> str:
    rules = rules or pages.load_rules()
    body = "\n".join(
        f"{i.id}. link: {i.anchor} | title: {i.title} | content: {i.first_lines}" for i in items
    )
    return f"Page types:\n{_types_text(rules)}\n\nPages:\n{body}"


def request_text(items: list[Item]) -> str:
    """The exact request that would be sent, for a person to read first."""
    return f"MODEL: {MODEL}\n\nSYSTEM:\n{SYSTEM}\n\nUSER:\n{user_message(items)}"


def estimate(items: list[Item]) -> dict:
    """A rough size and price (about 4 characters a token; claude-haiku-5-5 at 0.10 in / 0.50 out per
    million tokens, as in usage.PRICES) with no call made."""
    chars = len(SYSTEM) + len(user_message(items))
    tin = chars // 4
    tout = 14 * max(1, len(items))
    return {
        "pages": len(items),
        "input_tokens": tin,
        "output_tokens": tout,
        "usd": round((tin * 0.10 + tout * 0.50) / 1e6, 5),
    }


def reply_text(content) -> str:
    """The text of a model reply: a plain string, or the "text" blocks of a list (thinking blocks dropped)."""
    if isinstance(content, str):
        return content
    return "".join(
        b.get("text", "") if isinstance(b, dict) else str(b)
        for b in content
        if not isinstance(b, dict) or b.get("type") == "text"
    )


def parse(reply: str, items: list[Item], rules: pages.Rules | None = None) -> dict[str, list[str]]:
    """{page key: [valid type codes]} from the model's JSON; anything else in the reply is ignored."""
    rules = rules or pages.load_rules()
    valid = {t.code for t in rules.types}
    m = re.search(r"\{.*\}", reply, re.S)
    try:
        results = json.loads(m.group(0))["results"] if m else []
    except (ValueError, KeyError, TypeError):
        return {}
    by_id = {i.id: i for i in items}
    out = {}
    for r in results:
        item = by_id.get(r.get("id")) if isinstance(r, dict) else None
        if item:
            out[item.key] = [t for t in r.get("types") or [] if t in valid]
    return out


def apply(db: CrawlState, typed: dict[str, list[str]], rules: pages.Rules | None = None) -> int:
    """Add the answered types to the pages; returns how many pages got a type."""
    rules = rules or pages.load_rules()
    topic = set(rules.topic_codes)
    n = 0
    for key, types in typed.items():
        if types and db.page(key) is not None:
            db.update(
                key, page_types=",".join(types), topic=int(bool(set(types) & topic)), via="model"
            )
            n += 1
    return n


def classify_batch(llm, items: list[Item]) -> dict[str, list[str]]:
    """ONE call to the model `llm` (a chat model for claude-haiku-5-5). Only called with a person's approval
    of the request shown by `request_text`."""
    from langchain_core.messages import HumanMessage, SystemMessage

    reply = llm.invoke([SystemMessage(SYSTEM), HumanMessage(user_message(items))])
    return parse(reply_text(reply.content), items)
