"""Harness kit: an eval the buyer runs themselves, built so neither side can tilt it.

Three commands, all run by the buyer:
  init  Turn an eval plan into a harness folder: harness.yaml (the settings) and gold.jsonl
        (the draft questions, answers blank).
  lock  After the buyer writes the answers: freeze the settings and gold set and record a
        fingerprint (SHA-256). The fingerprint is printed on the report, so anyone can check that
        the run used exactly the settings and answers that were agreed.
  run   Refuse to run if anything changed since the lock. Otherwise run every setup on the same
        questions with the same result count, then write a report: results, the accuracy-vs-cost
        frontier, and every question where a competitor beat Parallel.

The fingerprint hides the answers: it proves the gold set did not change without revealing it.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from html import escape as e
from pathlib import Path

import yaml

from . import config

DEFAULT_SETUPS = ["parallel:fast", "parallel:basic", "parallel:advanced", "exa", "tavily"]


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def fingerprint(folder: Path) -> dict:
    settings = yaml.safe_load((folder / "harness.yaml").read_text(encoding="utf-8"))
    canon = json.dumps(settings, sort_keys=True, separators=(",", ":")).encode()
    gold = (folder / "gold.jsonl").read_bytes()
    s_sha, g_sha = _sha(canon), _sha(gold)
    return {"fingerprint": _sha((s_sha + g_sha).encode())[:16], "settings_sha256": s_sha, "gold_sha256": g_sha,
            "settings": settings}


# ---------------------------------------------------------------- init
def init(plan_dir: str | None, name: str | None) -> Path:
    plan = Path(plan_dir) if plan_dir else None
    slug = name or (plan.name if plan else "harness")
    folder = config.OUT_DIR / "kits" / slug
    if (folder / "harness.lock.json").exists():
        raise SystemExit(f"{folder} is already locked. Pick another --name, or delete the folder to start over.")
    folder.mkdir(parents=True, exist_ok=True)
    setups = list(DEFAULT_SETUPS)
    if plan and (plan / "gold_search.template.jsonl").exists():
        (folder / "gold.jsonl").write_text((plan / "gold_search.template.jsonl").read_text(encoding="utf-8"), encoding="utf-8")
        chosen = next((a[key]["setups"] for a in (config.load_state().get("accounts") or []) for key in ("evalplan", "evalplan_hard")
                       if a.get(key, {}).get("path") and Path(a[key]["path"]).parent.resolve() == plan.resolve()), None)
        if chosen and chosen.get("track") == "search":  # the tiers the eval plan proposed for this use case
            setups = [f"parallel:{t}" for t in chosen["tiers"]] + ["exa", "tavily"]
    elif not (folder / "gold.jsonl").exists():
        (folder / "gold.jsonl").write_text(json.dumps({"id": "q01", "problem": "Your question", "answer": "",
                                                       "search_queries": ["3-6 word query"]}) + "\n", encoding="utf-8")
    (folder / "harness.yaml").write_text(
        "# Harness settings. Agree these with the vendor, then run `pgtm kit lock`. Any change after the lock\n"
        "# stops the run, so neither side can tune the test after seeing results.\n"
        + yaml.safe_dump({
            "name": slug,
            "track": "search",
            "setups": setups,                 # every setup gets the same questions and settings
            "results_per_query": 5,           # same result count for every vendor
            "queries": "question_only",       # every vendor gets only the question text
            "repeats": 3,                     # Parallel's eval guide: at least 3
            "vendor_settings": {              # each vendor called the way it returns passages that match the question
                "exa": {"contents": "highlights"},
                "tavily": {"search_depth": "advanced"},
            },
            "max_error_rate": 0.05,           # above this for any setup, the run is invalid: errors are not wrong answers
            "grading": "answer appears in a returned excerpt (recall@k); alternatives allowed as a list",
        }, sort_keys=False), encoding="utf-8")
    print(f"Kit created: {folder}\n  1. Write an answer for every question in gold.jsonl (you, not the vendor).\n"
          f"  2. Review harness.yaml with the vendor.\n  3. pgtm kit lock {folder}\n  4. pgtm kit run {folder}")
    return folder


# ---------------------------------------------------------------- lock
def leaks(rows: list[dict]) -> list[str]:
    """Question ids whose search queries contain the answer: a query like that finds the answer by itself."""
    from .scorecard.run import _norm
    out = []
    for r in rows:
        answers = r["answer"] if isinstance(r["answer"], list) else [r["answer"]]
        if any(_norm(a) and _norm(a) in _norm(q) for a in answers for q in r.get("search_queries") or []):
            out.append(r["id"])
    return out


def lock(folder: Path) -> dict:
    from .scorecard.run import read_gold
    rows = read_gold(folder / "gold.jsonl")  # stops if no row has an answer
    settings = yaml.safe_load((folder / "harness.yaml").read_text(encoding="utf-8"))
    leaked = leaks(rows)
    if leaked and settings.get("queries") != "question_only":
        raise SystemExit(f"Stopped: the search queries for {', '.join(leaked)} contain the answer. "
                         "Set `queries: question_only` in harness.yaml, or rewrite those queries.")
    fp = fingerprint(folder)
    rec = {k: v for k, v in fp.items() if k != "settings"} | {
        "gold_rows_answered": len(rows), "locked_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")}
    (folder / "harness.lock.json").write_text(json.dumps(rec, indent=2) + "\n", encoding="utf-8")
    print(f"Locked {folder.name}: fingerprint {rec['fingerprint']} ({len(rows)} answered questions). "
          "Share the fingerprint with the vendor now; the report will print the same one.")
    return rec


# ---------------------------------------------------------------- run
def _check_lock(folder: Path) -> dict:
    lock_file = folder / "harness.lock.json"
    if not lock_file.exists():
        raise SystemExit(f"Not locked yet. Write the answers, then run: pgtm kit lock {folder}")
    locked, now = json.loads(lock_file.read_text(encoding="utf-8")), fingerprint(folder)
    changed = [n for n, k in (("harness.yaml", "settings_sha256"), ("gold.jsonl", "gold_sha256")) if locked[k] != now[k]]
    if changed:
        raise SystemExit(f"Stopped: {' and '.join(changed)} changed since the lock ({locked['locked_at']}). "
                         "Undo the change, or agree it with the vendor and lock again.")
    return {**locked, "settings": now["settings"]}


def per_question(rows: list[dict]) -> dict[str, dict[str, float]]:
    """{question id: {setup: hit rate across repeats}}."""
    out: dict[str, dict[str, float]] = {}
    for r in rows:
        by: dict[str, list[bool]] = {}
        for c in r["cells"]:
            by.setdefault(c["id"], []).append(bool(c["hit"]))
        for qid, hits in by.items():
            out.setdefault(qid, {})[r["config"]] = sum(hits) / len(hits)
    return out


def head_to_head(pq: dict[str, dict[str, float]]) -> dict:
    """Best Parallel setup vs best other vendor, question by question."""
    res = {"wins": [], "ties": [], "losses": []}
    for qid, by in pq.items():
        par = [v for k, v in by.items() if k.startswith("parallel:")]
        oth = {k: v for k, v in by.items() if not k.startswith("parallel:")}
        if not par or not oth:
            continue
        best_k = max(oth, key=oth.get)
        row = {"id": qid, "parallel": max(par), "other": oth[best_k], "other_setup": best_k}
        res["wins" if row["parallel"] > row["other"] else "losses" if row["parallel"] < row["other"] else "ties"].append(row)
    return res


def run(client, folder: Path) -> Path:
    from .scorecard import run as sc
    locked = _check_lock(folder)
    s = locked["settings"]
    gold = sc.read_gold(folder / "gold.jsonl")
    known = {f"parallel:{m}" for m in config.pricing()["parallel"]["search"]} | set(sc.COMPETITORS)
    bad = [x for x in s["setups"] if x not in known]
    if bad:
        raise SystemExit(f"Unknown setup {bad}. Choose from: {', '.join(sorted(known))}")
    modes = [x.split(":", 1)[1] for x in s["setups"] if x.startswith("parallel:")]
    others = [x for x in s["setups"] if not x.startswith("parallel:")]
    rows = sc.search(client, modes, others, s["repeats"], k=s["results_per_query"], gold=gold,
                     question_only=s.get("queries") == "question_only", vendor_settings=s.get("vendor_settings"))
    limit = s.get("max_error_rate", 0.05)
    invalid = {r["config"]: r["error_rate"] for r in rows if r["error_rate"] > limit}
    ran = {r["config"] for r in rows}
    missing = [x for x in s["setups"] if x not in ran]
    pq = per_question(rows)
    h2h = head_to_head(pq)
    res = {"lock": {k: v for k, v in locked.items() if k != "settings"}, "settings": s, "demo": bool(getattr(client, "is_demo", False)),
           "not_run": missing, "invalid": invalid, "results": rows, "per_question": pq, "head_to_head": h2h}
    (folder / "results.json").write_text(json.dumps(res, indent=2, default=str), encoding="utf-8")
    path = folder / "report.html"
    path.write_text(render(res, {g["id"]: g for g in gold}), encoding="utf-8")
    print(f"Fingerprint {locked['fingerprint']} · report -> {path}")
    if invalid:
        raise SystemExit("INVALID RUN: too many failed calls for " + ", ".join(f"{k} ({v:.0%})" for k, v in invalid.items())
                         + f" (limit {limit:.0%}). Failed calls count as misses, so this comparison is unfair. Fix and rerun.")
    return path


# ---------------------------------------------------------------- report
def render(res: dict, gold: dict[str, dict]) -> str:
    from .report import CSS
    from .scorecard.render import _pareto, _scatter, _search_row
    lk, s, rows, h = res["lock"], res["settings"], res["results"], res["head_to_head"]
    front = _pareto(rows)
    parts = []
    if res["demo"]:
        parts.append('<div class="demo"><b>Demo data.</b> Simulated client, fictional questions. Not Parallel results.</div>')
    parts.append(f'<h1>Eval: {e(s["name"])}</h1><p class="sub">Run by the buyer on settings and answers frozen before the run. '
                 'Every setup got the same questions and the same number of results.</p>'
                 f'<div class="meta">fingerprint <b>{e(lk["fingerprint"])}</b> · locked {e(lk["locked_at"])} · '
                 f'{lk["gold_rows_answered"]} questions · {s["repeats"]} repeats · {s["results_per_query"]} results per query</div>')
    if res.get("invalid"):
        parts.append('<div class="demo"><b>Invalid run.</b> Too many failed calls for '
                     + e(", ".join(f"{k} ({v:.0%})" for k, v in res["invalid"].items()))
                     + '. Failed calls count as misses, so the comparison below is unfair to that vendor. Do not use it.</div>')
    if res["not_run"]:
        parts.append(f'<div class="box" style="margin-top:14px"><p><b>Not run:</b> {e(", ".join(res["not_run"]))} '
                     '(no API key, or demo mode). Results below compare only the setups that ran.</p></div>')
    tr = "".join(_search_row(r, r["config"] in front) for r in rows)
    parts.append('<h2>Results</h2><table><thead><tr><th>Setup</th><th>Recall@k</th><th>Error</th><th>Latency p50 / p95</th>'
                 f'<th>$ per 1K requests</th><th>Text returned (chars, median)</th></tr></thead><tbody>{tr}</tbody></table>'
                 f'<h2 style="font-size:14px">Recall vs cost</h2>{_scatter(rows, "$ per 1,000 requests")}')
    n = len(h["wins"]) + len(h["ties"]) + len(h["losses"])
    if n:
        parts.append(f'<h2>Question by question: best Parallel setup vs best other vendor</h2><p class="sub">Parallel ahead on '
                     f'<b>{len(h["wins"])}</b>, level on <b>{len(h["ties"])}</b>, behind on <b>{len(h["losses"])}</b> of {n} questions. '
                     'Every question where Parallel is behind is listed, so you can judge whether those cases matter to your product.</p>')
        if h["losses"]:
            lr = "".join(f'<tr><td>{e(x["id"])}</td><td>{e(gold.get(x["id"], {}).get("problem", ""))}</td>'
                         f'<td class="n">{x["parallel"]:.0%}</td><td class="n">{x["other"]:.0%} <small>{e(x["other_setup"])}</small></td></tr>'
                         for x in sorted(h["losses"], key=lambda x: x["parallel"] - x["other"]))
            parts.append('<table><thead><tr><th>#</th><th>Question where Parallel is behind</th><th>Parallel</th><th>Best other</th></tr></thead>'
                         f'<tbody>{lr}</tbody></table>')
    else:
        parts.append('<h2>Question by question</h2><p class="sub">No other vendor ran, so there is no head-to-head comparison.</p>')
    parts.append('<h2>How to check this report</h2><div class="box">'
                 f'<p>Settings SHA-256: <code>{e(lk["settings_sha256"])}</code></p><p>Gold set SHA-256: <code>{e(lk["gold_sha256"])}</code></p>'
                 '<p>Recompute both from harness.yaml and gold.jsonl. If they match, this report used exactly the settings and answers '
                 'that were locked. The answers stay private: the hash proves they did not change without revealing them.</p></div>')
    return (f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>Eval · {e(s["name"])}</title><style>{CSS}</style></head><body><div class="wrap">{"".join(parts)}</div></body></html>')


def main(client, args) -> None:
    if args.action == "init":
        init(args.plan, args.name)
        return
    if not args.folder:
        raise SystemExit("Give the kit folder, e.g. pgtm kit run out/kits/legora-ab")
    folder = Path(args.folder)
    if args.action == "lock":
        lock(folder)
    else:
        run(client, folder)
