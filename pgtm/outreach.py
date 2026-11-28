"""Outreach agent: a first email to the technical buyer at each top account, saved as a draft only.

For each of the top N accounts (by score) the Task API writes one email from what the pipeline
already knows: the AI product, its web-data use case, the current provider, the brief's why-now
and angle, and the latest trigger events. The hook must be a dated, public fact, and the run
returns the page it came from, so a human can check it before sending.

Nothing is sent. Drafts are written to out/<workspace>/outreach.json; Gmail drafts are created
from that file by the operator (see README), never sent automatically.
"""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor

from . import config
from .basis import as_dict, basis_by_field
from .score import NOT_FOUND

STYLE = (
    "Write as Valerie Vu, in her voice: warm and direct, not clever; plain short sentences; intensifiers like "
    "'really' or 'very' are fine. 110-160 words in the body, 3 short paragraphs, no bullet points, no bold, no links "
    "except at most one source link. Open with 'Hi <first name>,' and one sentence that names a specific, dated, "
    "public development at the company (the hook) and why it is impressive. Second paragraph: connect the hook to one "
    "concrete place their product depends on live web data, and say how Parallel's web research APIs (Search, "
    "Extract, Task, FindAll, Monitor) would help there, in one or two sentences, with no invented customer names, "
    "numbers or benchmarks. Do not claim Valerie works at Parallel or any title. If a current web provider is known, "
    "mention it neutrally and offer a side-by-side eval on their own questions rather than criticising it. "
    "Third paragraph, the ask: 'Would you be open to a meeting or call?' plus one short line, no proposed times. "
    "Close with 'Thanks, <first name>.' on its own line, then 'Best,' and 'Valerie Vu'. Subject: under 8 words, "
    "specific to the company, no clickbait."
)

SCHEMA = {
    "type": "object",
    "properties": {
        "subject": {"type": "string", "description": "Email subject line, under 8 words."},
        "body": {"type": "string", "description": "The full email body in plain text with line breaks, following the style guide exactly."},
        "hook": {"type": "string", "description": "The dated public fact the email opens with, in one sentence."},
        "hook_source_url": {"type": "string", "description": "URL of the page that states the hook."},
    },
    "required": ["subject", "body", "hook", "hook_source_url"],
    "additionalProperties": False,
}


def _v(x) -> str:
    s = str(x or "").strip()
    return "" if s.lower() in NOT_FOUND else s


def _one(client, a: dict, processor: str) -> dict:
    f, b = a["fields"], a.get("brief") or {}
    sig = "; ".join(f"{s.get('date', '')[:10]} {s.get('signal_type')}: {s.get('summary')}" for s in (a.get("signals") or [])[:3])
    inp = {
        "company_name": a["name"], "company_website": a["url"],
        "recipient_name": _v(f.get("technical_buyer_name")) or "the engineering leader",
        "recipient_title": _v(f.get("technical_buyer_title")),
        "ai_product": _v(f.get("agent_product")), "ai_initiative": _v(f.get("ai_initiative")),
        "web_data_use_case": _v(f.get("web_data_use_case")), "current_web_provider": _v(f.get("current_web_provider")),
        "why_now": _v(b.get("why_now")), "angle": _v(b.get("parallel_angle")), "recent_events": sig,
        "style_guide": STYLE,
    }
    run = client.task_run.create(input=inp, processor=processor,
                                 task_spec={"output_schema": {"type": "json", "json_schema": SCHEMA}},
                                 metadata={"account": a["name"][:100], "kind": "outreach"})
    res = as_dict(client.task_run.result(run.run_id, api_timeout=900))
    out = res["output"]["content"]
    basis = basis_by_field(res["output"].get("basis"))
    return {"account": a["name"], "domain": config.domain(a["url"]), "rank": None, "tier": a.get("tier"),
            "score": a.get("score"), "to_name": inp["recipient_name"], "to_title": inp["recipient_title"],
            "run_id": run.run_id, **out, "hook_confidence": (basis.get("hook") or {}).get("confidence"),
            "hook_citations": [c["url"] for c in (basis.get("hook") or {}).get("citations", [])][:3]}


def draft(client, top_n: int = 25, processor: str = "core") -> list[dict]:
    st = config.load_state()
    top = (st.get("accounts") or [])[:top_n]
    with ThreadPoolExecutor(max_workers=8) as pool:
        drafts = list(pool.map(lambda a: _one(client, a, processor), top))
    for i, d in enumerate(drafts, 1):
        d["rank"] = i
        print(f"  draft {d['run_id']} -> {d['account']}: {d['subject']}")
    path = config.OUT_DIR / "outreach.json"
    prev = {d["domain"]: d for d in (json.loads(path.read_text()) if path.exists() else [])}
    for d in drafts:  # keep Gmail draft ids from an earlier save
        if prev.get(d["domain"], {}).get("gmail_draft_id"):
            d["gmail_draft_id"] = prev[d["domain"]]["gmail_draft_id"]
    path.write_text(json.dumps(drafts, indent=2), encoding="utf-8")
    print(f"Drafts -> {path} (nothing sent)")
    return drafts
