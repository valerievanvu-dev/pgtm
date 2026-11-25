"""Step 4: buying signals. One always-on Monitor per top account, with structured output."""
from __future__ import annotations

from . import config
from .basis import as_dict, basis_by_field

SIGNAL_SCHEMA = {
    "type": "object",
    "properties": {
        "signal_type": {
            "type": "string",
            "description": (
                "One of: funding (a new round or investment), product_launch (a new product, agent or major feature), "
                "leadership_change (an executive or founder joins, leaves or changes role), new_team_member (a notable "
                "person joins the team below executive level, e.g. a head of AI, a senior engineer or a GTM leader), "
                "hiring (open job postings), partnership, competitor_mention, other."),
        },
        "person_name": {"type": "string", "description": "For leadership_change or new_team_member: the person's full name. Otherwise ''."},
        "person_title": {"type": "string", "description": "For leadership_change or new_team_member: the person's new title. Otherwise ''."},
        "summary": {"type": "string", "description": "One sentence describing what happened, with the date."},
        "why_it_matters": {
            "type": "string",
            "description": "One sentence on why this could create a need for a web search, research or monitoring API.",
        },
    },
    "required": ["signal_type", "summary", "why_it_matters", "person_name", "person_title"],
    "additionalProperties": False,
}


# Bump when SIGNAL_SCHEMA or the query template changes: older monitors are replaced, because a
# monitor's output schema cannot be updated in place.
SCHEMA_VERSION = 2


def create_monitors(client) -> list[dict]:
    cfg, state = config.icp()["monitors"], config.load_state()
    accounts = state.get("accounts") or []
    if not accounts:
        raise SystemExit("No accounts yet. Run `pgtm tam` and `pgtm score` first.")
    top = accounts[: cfg["top_n"]]
    keep_names = {a["name"] for a in top}
    monitors = []
    for m in state.get("monitors", []):
        current = m.get("schema_v") == SCHEMA_VERSION
        if m["account"] in keep_names and current:
            monitors.append(m)
            continue
        # Left the top list, or built with an older event schema: stop it (outdated ones are recreated below).
        why = "no longer a top account" if m["account"] not in keep_names else "outdated event types, replacing"
        try:
            client.monitor.cancel(m["monitor_id"])
            print(f"  cancelled monitor {m['monitor_id']} -> {m['account']} ({why})")
        except Exception as exc:  # already cancelled or gone: drop it from state either way
            print(f"  could not cancel {m['monitor_id']} ({m['account']}): {exc}; removed from state")
    existing = {m["account"] for m in monitors}
    for a in top:
        if a["name"] in existing:
            continue
        kwargs = dict(
            type="event_stream",
            frequency=cfg["frequency"],
            processor=cfg["processor"],
            settings={
                "query": cfg["query_template"].format(name=a["name"], url=a["url"]).strip(),
                "include_backfill": cfg["include_backfill"],
                "output_schema": {"type": "json", "json_schema": SIGNAL_SCHEMA},
            },
            metadata={"account": a["name"][:512], "candidate_id": a["candidate_id"][:512]},
        )
        if cfg.get("webhook_url"):
            kwargs["webhook"] = {"url": cfg["webhook_url"], "event_types": ["monitor.event.detected"]}
        m = client.monitor.create(**kwargs)
        monitors.append({"account": a["name"], "monitor_id": m.monitor_id, "schema_v": SCHEMA_VERSION})
        print(f"  monitor {m.monitor_id} -> {a['name']}")
    state["monitors"] = monitors
    config.save_state(state)
    return monitors


def pull_events(client) -> int:
    state = config.load_state()
    by_name = {a["name"]: a for a in state.get("accounts", [])}
    total = 0
    for m in state.get("monitors", []):
        page = as_dict(client.monitor.events(m["monitor_id"], limit=20))
        sigs = []
        for e in page.get("events", []):
            if e.get("event_type") not in (None, "event_stream"):
                continue  # skip completion / error events
            out = e.get("output") or {}
            content = out.get("content")
            sigs.append({
                "event_id": e["event_id"],
                "date": e.get("event_date"),
                **(content if isinstance(content, dict) else {"signal_type": "other", "summary": str(content), "why_it_matters": ""}),
                "basis": basis_by_field(out.get("basis")),
            })
        if m["account"] in by_name:
            by_name[m["account"]]["signals"] = sigs
        total += len(sigs)
        print(f"  {m['account']}: {len(sigs)} signal(s)")
    config.save_state(state)
    return total
