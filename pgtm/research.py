"""Step 6: Deep Research report for the very top accounts (Task API, text output).

A text output schema switches the Task API into Deep Research mode: it returns a long
markdown report with inline citations instead of fixed fields. This is the pre-meeting
read for a Tier A account.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from . import config
from .basis import as_dict

PROMPT = (
    "Account research for a first sales meeting about web search and research APIs for AI agents. "
    "Cover: (1) what the company's AI product does and who buys it; (2) every place the product depends on "
    "live web data; (3) what is publicly known about its current search, retrieval or crawling stack; "
    "(4) the last 12 months of funding, launches, partnerships and leadership changes, with dates; "
    "(5) the engineering and AI leaders and what they have said publicly about accuracy, latency or cost; "
    "(6) the strongest reason they would buy a web research API now, and the strongest reason they would not. "
    "Cite every claim. Say plainly when something could not be verified."
)


def _one(client, acct: dict, processor: str) -> dict:
    run = client.task_run.create(
        input=f"{acct['name']} ({acct['url']}). {PROMPT}",
        processor=processor,
        task_spec={"output_schema": {"type": "text", "description": "A markdown report with section headings and inline citations."}},
        metadata={"account": acct["name"][:100], "kind": "deep_research"},
    )
    res = as_dict(client.task_run.result(run.run_id, api_timeout=1800))
    out = res["output"]
    cites = sorted({c["url"] for b in (out.get("basis") or []) for c in (b.get("citations") or [])})
    content = out.get("content") or ""
    if not isinstance(content, str):  # defensive: a JSON answer is shown as a code block, not dropped
        import json
        content = "```json\n" + json.dumps(content, indent=2) + "\n```"
    return {"run_id": run.run_id, "processor": processor, "markdown": content, "sources": cites}


def deep_research(client) -> int:
    cfg, state = config.icp().get("deep_research", {}), config.load_state()
    top = (state.get("accounts") or [])[: cfg.get("top_n", 3)]
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(lambda a: _one(client, a, cfg.get("processor", "pro")), top))
    for a, r in zip(top, results):
        a["deep_research"] = r
        print(f"  deep research {r['run_id']} ({r['processor']}) -> {a['name']}: {len(r['markdown'])} chars, {len(r['sources'])} sources")
    config.save_state(state)
    return len(results)
