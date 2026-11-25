"""Step 5: cited account brief for the top accounts, using the Task API."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from . import config
from .basis import as_dict, basis_by_field

BRIEF_SCHEMA = {
    "type": "object",
    "properties": {
        "why_now": {"type": "string", "description": "Two sentences: the most recent, dated developments that make this a good time to reach out."},
        "parallel_angle": {
            "type": "string",
            "description": "Which web capability (search, extract, deep research, entity discovery, or monitoring) this company most plausibly needs, and for which product workflow.",
        },
        "likely_objection": {"type": "string", "description": "The most likely reason this company would say no (e.g. existing provider, in-house crawler, cost)."},
        "discovery_questions": {"type": "string", "description": "Three discovery questions for a first call, separated by ' | '."},
    },
    "required": ["why_now", "parallel_angle", "likely_objection", "discovery_questions"],
    "additionalProperties": False,
}


def _one(client, acct: dict, processor: str) -> dict:
    run = client.task_run.create(
        input={
            "company_name": acct["name"],
            "company_url": acct["url"],
            "agent_product": str(acct["fields"].get("agent_product", "")),
            "web_data_use_case": str(acct["fields"].get("web_data_use_case", "")),
        },
        processor=processor,
        task_spec={"output_schema": {"type": "json", "json_schema": BRIEF_SCHEMA}},
        metadata={"account": acct["name"][:100]},
    )
    res = as_dict(client.task_run.result(run.run_id, api_timeout=600))
    return {"run_id": run.run_id, **res["output"]["content"], "basis": basis_by_field(res["output"].get("basis"))}


def write_briefs(client) -> int:
    cfg, state = config.icp()["briefs"], config.load_state()
    top = (state.get("accounts") or [])[: cfg["top_n"]]
    with ThreadPoolExecutor(max_workers=5) as pool:  # Task runs are async server-side; poll them in parallel
        results = list(pool.map(lambda a: _one(client, a, cfg["processor"]), top))
    for a, b in zip(top, results):
        a["brief"] = b
        print(f"  brief {b['run_id']} -> {a['name']}")
    config.save_state(state)
    return len(results)
