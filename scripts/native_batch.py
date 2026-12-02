"""The one small model call that types native-script pages the keyword lists could not read.

uv run python scripts/native_batch.py --crawl scratch/crawl_check2                 # build and show the request, no call
uv run python scripts/native_batch.py --crawl scratch/crawl_check2 --send          # make the ONE call (claude-haiku-5-5)

The request is written to <crawl>/native_batch_request.txt first. --send refuses when the estimate is over
--max-usd (default 0.05). The answer is applied to a COPY of nothing: it is printed and written to
<crawl>/native_batch_result.json; the crawl states are not changed (pass --apply to add the types).
"""

import argparse
import json
from pathlib import Path

from asics_agent.crawl import native, pages
from asics_agent.crawl.state import CrawlState


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--crawl", type=Path, required=True)
    ap.add_argument("--send", action="store_true")
    ap.add_argument(
        "--apply", action="store_true", help="add the answered types to the crawl states"
    )
    ap.add_argument("--max-usd", type=float, default=0.05)
    args = ap.parse_args()
    dbs = {}
    for city in sorted(p for p in args.crawl.iterdir() if p.is_dir()):
        for path in sorted((city / "crawl").glob("*.db")):
            dbs[(city.name, path.stem)] = CrawlState(path)
    items, owner = [], {}
    for (city, agency), db in dbs.items():
        for it in native.candidates(db):
            it.id = len(items) + 1
            items.append(it)
            owner[it.id] = (city, agency)
    est = native.estimate(items)
    (args.crawl / "native_batch_request.txt").write_text(native.request_text(items))
    print(json.dumps(est), "->", args.crawl / "native_batch_request.txt")
    if not args.send:
        return
    if est["usd"] > args.max_usd:
        raise SystemExit(f"estimate ${est['usd']} is over the ${args.max_usd} limit: not sent")
    from langchain_anthropic import ChatAnthropic

    from asics_agent.services import check_model

    llm = ChatAnthropic(model=check_model(native.MODEL), max_tokens=4000)
    from langchain_core.messages import HumanMessage, SystemMessage

    reply = llm.invoke([SystemMessage(native.SYSTEM), HumanMessage(native.user_message(items))])
    text = native.reply_text(reply.content)
    usage = getattr(reply, "usage_metadata", {}) or {}
    typed = native.parse(text, items)
    cost = (usage.get("input_tokens", 0) * 0.10 + usage.get("output_tokens", 0) * 0.50) / 1e6
    out = {"usage": usage, "usd": round(cost, 5), "typed": typed, "raw": text}
    (args.crawl / "native_batch_result.json").write_text(
        json.dumps(out, indent=1, ensure_ascii=False)
    )
    topic = set(pages.load_rules().topic_codes)
    print(
        f"tokens {usage}; about ${cost:.5f}; {len(typed)} pages answered, "
        f"{sum(bool(v) for v in typed.values())} typed, {sum(bool(set(v) & topic) for v in typed.values())} as topic"
    )
    if args.apply:
        for (city, agency), db in dbs.items():
            mine = {k: v for k, v in typed.items() if db.page(k) is not None}
            print(city, agency, "typed", native.apply(db, mine))


if __name__ == "__main__":
    main()
