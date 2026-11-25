"""Slack digest of new trigger events from Monitor.

Each run: pull Monitor events, re-score, keep only events not alerted before, and post
one Slack message (Block Kit) via an Incoming Webhook. Funding, leadership changes and
competitor mentions go first. Accounts that moved up a tier are called out too.
Run it daily from cron or the included GitHub Actions workflow.
"""
from __future__ import annotations

import json
import re
import os
from datetime import date, timedelta

from . import config, refresh, score, signals

EMOJI = {"funding": ":moneybag:", "leadership_change": ":bust_in_silhouette:", "new_team_member": ":wave:",
         "competitor_mention": ":crossed_swords:",
         "hiring": ":hammer_and_wrench:", "product_launch": ":rocket:", "partnership": ":handshake:", "other": ":newspaper:"}
TIER_RANK = {"A": 3, "B": 2, "C": 1}
MAX_EVENTS = 20


def _esc(t) -> str:
    return str(t or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _contact(a: dict) -> str:
    f = a["fields"]
    for p in ("technical_buyer", "backup_contact"):
        n = str(f.get(f"{p}_name") or "")
        if n and n.lower() != "not found":
            url = str(f.get(f"{p}_profile_url") or "")
            who = f"{_esc(n)}, {_esc(f.get(f'{p}_title', ''))}"
            return f"<{url}|{who}>" if url.startswith("http") else who
    return "not found publicly"

_MONTHS = {m: i + 1 for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}
_DATE_RE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b|\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(?:(\d{1,2}),?\s+)?(\d{4})\b", re.I)


def happened_on(summary: str) -> date | None:
    """Latest date written in an event summary. Monitor's own event_date is when it found the news, not when it happened."""
    found = []
    for m in _DATE_RE.finditer(summary or ""):
        try:
            if m.group(1):
                found.append(date(int(m.group(1)), int(m.group(2)), int(m.group(3))))
            else:  # "March 2025" counts as the end of that month, so it is not dropped too early
                y, mo = int(m.group(6)), _MONTHS[m.group(4)[:3].lower()]
                d = int(m.group(5)) if m.group(5) else (date(y + mo // 12, mo % 12 + 1, 1) - timedelta(days=1)).day
                found.append(date(y, mo, d))
        except ValueError:
            continue
    return max(found) if found else None


def collect(state: dict, cfg: dict, prev_tiers: dict[str, str]) -> tuple[list[dict], list[dict]]:
    seen = set(state.get("alerted_event_ids", []))
    floor = TIER_RANK[cfg.get("min_tier", "C")]
    prio = cfg.get("priority_signals", [])
    max_age = cfg.get("max_event_age_days", 30)
    events, moves = [], []
    for a in state.get("accounts", []):
        before, now = prev_tiers.get(a["name"]), a.get("tier", "C")
        if before and TIER_RANK[now] > TIER_RANK[before]:
            moves.append({"account": a, "before": before, "after": now})
        if TIER_RANK[now] < floor:
            continue
        for s in a.get("signals") or []:
            kind = s.get("signal_type", "other")
            if s["event_id"] in seen or kind not in cfg.get("include_signals", [kind]):
                continue
            when = happened_on(str(s.get("summary") or ""))
            if max_age and when and (date.today() - when).days > max_age:
                continue  # older news a new monitor picked up on its first check
            cite = next((c["url"] for b in (s.get("basis") or {}).values() for c in b.get("citations", [])), "")
            events.append({"account": a, "signal": s, "kind": kind, "priority": kind in prio, "source": cite})
    events.sort(key=lambda x: (not x["priority"], -x["account"].get("score", 0), x["signal"].get("date") or ""))
    return events, moves


def _short(s: str, n: int = 90) -> str:
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def blocks(events: list[dict], moves: list[dict], demo: bool, changes: dict[str, list[dict]] | None = None) -> dict:
    changes = changes or {}
    n_prio = sum(e["priority"] for e in events)
    n_acc = len({e["account"]["name"] for e in events})
    title = (f"{len(events)} new trigger event{'s' if len(events) != 1 else ''} at {n_acc} account{'s' if n_acc != 1 else ''}"
             + (f" · {n_prio} priority" if n_prio else ""))
    out = [{"type": "header", "text": {"type": "plain_text", "text": f"Parallel prospecting: {title}"}},
           {"type": "context", "elements": [{"type": "mrkdwn", "text": f"{date.today():%a %b %d} · Monitor events since the last digest"
                                             + (" · *DEMO DATA, fictional companies*" if demo else "")}]}]
    if moves:
        out.append({"type": "section", "text": {"type": "mrkdwn", "text": "*Moved up a tier*\n" + "\n".join(
            f"• <{m['account']['url']}|{_esc(m['account']['name'])}> {m['before']} → *{m['after']}* ({m['account'].get('score', 0):g})"
            for m in moves)}})
    # One block per account (all its new events together), priority accounts first.
    groups: dict[str, list[dict]] = {}
    for ev in events:
        groups.setdefault(ev["account"]["name"], []).append(ev)
    ordered = sorted(groups.values(), key=lambda g: (not any(x["priority"] for x in g), -g[0]["account"].get("score", 0)))
    section = None
    for g in ordered[:MAX_EVENTS]:
        label = "Priority" if any(x["priority"] for x in g) else "Other signals"
        if label != section:
            out += [{"type": "divider"}, {"type": "section", "text": {"type": "mrkdwn", "text": f"*{label}*"}}]
            section = label
        a = g[0]["account"]
        f = a["fields"]
        meta = " · ".join(x for x in [f"Tier {a.get('tier')} ({a.get('score', 0):g})", str(f.get("industry", "")).replace("_", " "),
                                       str(f.get("funding_stage", ""))] if x)
        lines = [f"*<{a['url']}|{_esc(a['name'])}>* · {_esc(meta)}"]
        for ev in sorted(g, key=lambda x: (not x["priority"], x["signal"].get("date") or ""), reverse=False):
            s = ev["signal"]
            src = f" <{ev['source']}|source>" if ev["source"] else ""
            who = ", ".join(x for x in (str(s.get("person_name") or ""), str(s.get("person_title") or "")) if x)
            who = f" ({_esc(who)})" if who and who.split(",")[0] not in str(s.get("summary") or "") else ""
            lines.append(f"{EMOJI.get(ev['kind'], ':newspaper:')} *{_esc(ev['kind'].replace('_', ' '))}:* {_esc(s.get('summary'))}{who}{src}\n"
                         f"      _{_esc(s.get('why_it_matters'))}_")
        for c in changes.get(a["name"], []):
            lines.append(f":arrows_counterclockwise: *Updated {_esc(c['label'])}:* {_esc(_short(c['old']))} → *{_esc(_short(c['new']))}*")
        lines.append(f":dart: Contact: {_contact(a)}")
        out.append({"type": "section", "text": {"type": "mrkdwn", "text": "\n".join(lines)[:2900]}})
    if len(ordered) > MAX_EVENTS:
        out.append({"type": "context", "elements": [{"type": "mrkdwn", "text": f"+{len(ordered) - MAX_EVENTS} more accounts in out/report.html"}]})
    if not events and not moves:
        out.append({"type": "section", "text": {"type": "mrkdwn", "text": "No new trigger events today."}})
    return {"text": f"Parallel prospecting: {title}", "blocks": out}


def _refresh(client, events: list[dict], cfg: dict) -> dict[str, list[dict]]:
    """Re-enrich the fields each account's new events affect (see alerts.refresh_fields)."""
    by_acct: dict[str, tuple[dict, set, list]] = {}
    for ev in events:
        a, kinds, sigs = by_acct.setdefault(ev["account"]["name"], (ev["account"], set(), []))
        kinds.add(ev["kind"]); sigs.append(ev["signal"])
    todo = [(a, refresh.fields_for(k, cfg), s) for a, k, s in by_acct.values()]
    todo = [t for t in todo if t[1]]
    if todo:
        print(f"Refreshing lead data for {len(todo)} account(s) with new events")
    return refresh.refresh_accounts(client, todo, cfg.get("refresh_processor", "core"))


def run(client, dry_run: bool = False, demo: bool = False, no_refresh: bool = False) -> dict:
    cfg = config.icp().get("alerts", {})
    state = config.load_state()
    if not state.get("monitors"):
        raise SystemExit("No monitors yet. Run `pgtm run` (or `pgtm signals create`) first.")
    prev = {a["name"]: a.get("tier") for a in state.get("accounts", [])}
    print("Pulling Monitor events"); signals.pull_events(client)
    score.score_all()
    state = config.load_state()
    events, moves = collect(state, cfg, prev)
    changes: dict[str, list[dict]] = {}
    if events and not no_refresh and not demo and cfg.get("refresh_fields"):
        changes = _refresh(client, events, cfg)
        if any(changes.values()):
            config.save_state(state)
            score.score_all()  # funding or product changes can move the score
            state = config.load_state()
            events, moves = collect(state, cfg, prev)
    payload = blocks(events, moves, demo, changes)
    config.OUT_DIR.mkdir(parents=True, exist_ok=True)
    (config.OUT_DIR / "slack_preview.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    (config.OUT_DIR / "slack_preview.html").write_text(preview_html(payload), encoding="utf-8")
    print(f"{len(events)} new event(s), {len(moves)} tier move(s); preview in out/slack_preview.html")

    if not events and not moves and not cfg.get("post_when_empty"):
        print("Nothing new; not posting.")
        return payload
    url = os.environ.get("SLACK_WEBHOOK_URL")
    if dry_run or demo or not url:
        print("Dry run: not posted" + ("" if url or dry_run or demo else " (set SLACK_WEBHOOK_URL in .env to post)"))
        return payload
    import httpx
    r = httpx.post(url, json=payload, timeout=30)
    if r.status_code != 200:
        raise SystemExit(f"Slack rejected the message: {r.status_code} {r.text[:200]}")
    state["alerted_event_ids"] = sorted(set(state.get("alerted_event_ids", [])) | {e["signal"]["event_id"] for e in events})
    config.save_state(state)
    print("Posted to Slack")
    return payload


def preview_html(payload: dict) -> str:
    """Approximate Slack rendering of the Block Kit payload, for checking and screenshots."""
    import re
    from html import escape
    emoji = {":moneybag:": "💰", ":bust_in_silhouette:": "👤", ":crossed_swords:": "⚔️", ":hammer_and_wrench:": "🛠️",
             ":rocket:": "🚀", ":handshake:": "🤝", ":newspaper:": "📰", ":dart:": "🎯", ":wave:": "👋",
             ":arrows_counterclockwise:": "🔄"}

    def md(t: str) -> str:
        t = t.replace("&lt;", "\x00").replace("&gt;", "\x01").replace("&amp;", "&")
        t = escape(t).replace("\x00", "&lt;").replace("\x01", "&gt;")
        t = re.sub(r"&lt;(https?://[^|]+?)\|(.+?)&gt;", r'<a href="\1">\2</a>', t)
        t = re.sub(r"\*(.+?)\*", r"<b>\1</b>", t)
        t = re.sub(r"(?<![\w/])_(.+?)_(?![\w])", r"<i>\1</i>", t)
        for k, v in emoji.items():
            t = t.replace(k, v)
        return t.replace("\n", "<br>")
    rows = []
    for b in payload["blocks"]:
        if b["type"] == "header":
            rows.append(f'<div class="h">{escape(b["text"]["text"])}</div>')
        elif b["type"] == "context":
            rows.append(f'<div class="c">{md(b["elements"][0]["text"])}</div>')
        elif b["type"] == "divider":
            rows.append('<hr>')
        else:
            rows.append(f'<div class="s">{md(b["text"]["text"])}</div>')
    css = ("body{margin:0;background:#f8f8f8;font:15px/1.46 -apple-system,'Segoe UI',Lato,sans-serif;color:#1d1c1d}"
           ".m{max-width:640px;margin:24px auto;background:#fff;border:1px solid #ddd;border-radius:8px;padding:16px 20px;display:flex;gap:12px}"
           ".av{width:36px;height:36px;border-radius:6px;background:#2f5bea;color:#fff;font-weight:700;display:flex;align-items:center;justify-content:center;flex:none}"
           ".n{font-weight:900}.n small{font-weight:400;color:#616061;font-size:12px;margin-left:6px}"
           ".h{font-size:18px;font-weight:900;margin:4px 0}.c{font-size:12px;color:#616061;margin:4px 0}"
           ".s{margin:8px 0}hr{border:0;border-top:1px solid #e8e8e8;margin:10px 0}a{color:#1264a3;text-decoration:none}")
    return (f'<!DOCTYPE html><html><head><meta charset="utf-8"><title>Slack preview</title><style>{css}</style></head><body>'
            f'<div class="m"><div class="av">P</div><div><div class="n">pgtm alerts<small>APP · 7:07 AM</small></div>{"".join(rows)}</div></div></body></html>')
