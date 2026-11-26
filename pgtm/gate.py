"""Eval regression gate: fail a change if quality drops below the saved baseline.

Unit tests (tests/) check logic. This gate checks quality: it runs evals and compares the
numbers to scorecard/baseline.json. It exits 1 on any failure, so CI marks the pull request red.

Two tiers:
  demo  Offline, free, deterministic. The fake client returns the same answers every time, so
        metrics must match the baseline exactly; any change means the code changed behaviour.
        Also checks the eval plan's structure (12 questions, 6 recent, weights sum to 100).
  live  Real Parallel API on your private gold set (scorecard/gold_enrichment.jsonl). Results vary
        between runs, so each metric gets a tolerance band instead of an exact match. Skipped when
        there is no API key or no real gold set.

Baselines change only on purpose: `pgtm gate --tier demo --update-baseline` rewrites the numbers,
and committing that file in a pull request is the reviewable decision that the new level is fine.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone

from . import config

BASELINE = config.ROOT / "scorecard" / "baseline.json"
DEFAULT_TOL = {"accuracy_drop": 0.05, "wrong_rate_rise": 0.05, "max_error_rate": 0.05, "p95_ratio": 1.5}
GATED = ("accuracy", "wrong_rate", "abstain_rate")


class Report:
    def __init__(self):
        self.rows: list[tuple[str, str, str]] = []

    def check(self, name: str, ok: bool, detail: str) -> None:
        self.rows.append(("PASS" if ok else "FAIL", name, detail))

    def skip(self, name: str, why: str) -> None:
        self.rows.append(("SKIP", name, why))

    @property
    def failed(self) -> bool:
        return any(s == "FAIL" for s, _, _ in self.rows)

    def markdown(self, title: str) -> str:
        icon = {"PASS": "✅", "FAIL": "❌", "SKIP": "⏭️", "MISS": "🔎"}
        lines = [f"## {title}: {'FAILED' if self.failed else 'passed'}", "", "| | Check | Detail |", "|---|---|---|"]
        lines += [f"| {icon[s]} | {n} | {d} |" for s, n, d in self.rows]
        return "\n".join(lines) + "\n"


def _load_baseline() -> dict:
    return json.loads(BASELINE.read_text(encoding="utf-8")) if BASELINE.exists() else {}


def _metrics(rows: list[dict]) -> dict:
    keep = GATED + ("error_rate", "p95_s", "calibration")
    return {r["config"]: {k: r[k] for k in keep if k in r} for r in rows}


# ---------------------------------------------------------------- demo tier
def demo(rep: Report) -> dict:
    from . import evalplan, score, tam
    from .demo import FakeParallel
    from .scorecard import run as sc

    config.use_demo(True)
    client = FakeParallel()
    measured = {}
    enr = sc.enrichment(client, ["lite", "base", "core"], 1, gold=sc._load("gold_enrichment.jsonl", "example"))
    srch = sc.search(client, ["turbo", "fast", "basic", "advanced"], [], 1, gold=sc._load("gold_search.jsonl", "example"))
    measured.update(_metrics(enr))
    measured.update({k: {m: v[m] for m in ("accuracy", "error_rate")} for k, v in _metrics(srch).items()})

    base = _load_baseline().get("demo", {})
    for cfg_name, m in measured.items():
        b = base.get(cfg_name)
        if b is None:
            rep.skip(f"demo {cfg_name}", "no baseline yet: run `pgtm gate --tier demo --update-baseline`")
            continue
        for k in GATED:
            if k in m and k in b:
                rep.check(f"demo {cfg_name} {k}", abs(m[k] - b[k]) < 1e-9, f"{m[k]:.3f} (baseline {b[k]:.3f}, must match exactly)")

    # Better processors must never do worse: a sanity rule the fake client is built to satisfy.
    acc = {r["processor"]: r["accuracy"] for r in enr}
    rep.check("demo accuracy rises with processor tier", acc["lite"] <= acc["base"] <= acc["core"],
              " ≤ ".join(f"{p} {acc[p]:.0%}" for p in ("lite", "base", "core")))

    # Eval plan structure, end to end through the pipeline.
    tam.build_tam(client, poll_s=0)
    score.score_all()
    evalplan.write_plans(client, top_n=3)
    for a in (config.load_state().get("accounts") or [])[:3]:
        p = a["evalplan"]
        qs = p["gold_questions"]
        recent = sum(bool(q.get("needs_recent_data")) for q in qs)
        crit = {r["criterion"] for r in p["decision_criteria"]}
        weights = sum(r["weight"] for r in p["decision_criteria"])
        tmpl = (config.OUT_DIR / "evalplans" / evalplan.slug(a["name"]) / "gold_search.template.jsonl").read_text()
        blank = all(json.loads(l)["answer"] == "" for l in tmpl.splitlines() if l.strip())
        rep.check(f"eval plan {a['name']}: question mix", len(qs) == 12 and recent == 6, f"{len(qs)} questions, {recent} recent")
        rep.check(f"eval plan {a['name']}: criteria", crit == set(evalplan.CRITERIA) and weights == 100,
                  f"{len(crit)} criteria, weights sum {weights}")
        rep.check(f"eval plan {a['name']}: answers left to the buyer", blank, "template answers blank" if blank else "template has answers")
    return measured


# ---------------------------------------------------------------- live tier
def live(rep: Report, processors: list[str], repeats: int) -> dict:
    from .client import get_client
    from .scorecard import run as sc

    config.use_demo(False)
    if not os.environ.get("PARALLEL_API_KEY"):
        from dotenv import load_dotenv
        load_dotenv()
    if not os.environ.get("PARALLEL_API_KEY"):
        rep.skip("live", "PARALLEL_API_KEY not set")
        return {}
    try:
        gold = sc._load("gold_enrichment.jsonl", "real")
    except FileNotFoundError:
        rep.skip("live", "no scorecard/gold_enrichment.jsonl (in CI: set the GOLD_ENRICHMENT_JSONL secret)")
        return {}
    rows = sc.enrichment(get_client(False), processors, repeats, gold=gold)
    for r in rows:  # failure analysis: name every miss, not just the rate
        for c in r["cells"]:
            if c["verdict"] in ("wrong", "error"):
                rep.rows.append(("MISS", f"{r['config']} {c['id']} {c['field']}",
                                 f"got {str(c['got'])[:60]!r}, gold {c['want']!r} (confidence {c['confidence']})"))
    measured = _metrics(rows)
    bl = _load_baseline()
    base, tol = bl.get("live", {}), {**DEFAULT_TOL, **bl.get("tolerances", {})}
    for name, m in measured.items():
        rep.check(f"live {name} error rate", m["error_rate"] <= tol["max_error_rate"],
                  f"{m['error_rate']:.1%} (limit {tol['max_error_rate']:.0%})")
        hi, lo = m["calibration"].get("high", {}), m["calibration"].get("low", {})
        if (hi.get("n") or 0) >= 5 and (lo.get("n") or 0) >= 5:
            rep.check(f"live {name} calibration", hi["acc"] >= lo["acc"],
                      f"high-confidence {hi['acc']:.0%} vs low {lo['acc']:.0%}: confidence must mean something")
        else:
            rep.skip(f"live {name} calibration", "fewer than 5 high- or low-confidence fields")
        b = base.get(name)
        if not b:
            rep.skip(f"live {name} vs baseline", f"no baseline yet (accuracy now {m['accuracy']:.1%})")
            continue
        rep.check(f"live {name} accuracy", m["accuracy"] >= b["accuracy"] - tol["accuracy_drop"],
                  f"{m['accuracy']:.1%} (baseline {b['accuracy']:.1%}, may drop {tol['accuracy_drop']:.0%})")
        rep.check(f"live {name} wrong rate", m["wrong_rate"] <= b["wrong_rate"] + tol["wrong_rate_rise"],
                  f"{m['wrong_rate']:.1%} (baseline {b['wrong_rate']:.1%}, may rise {tol['wrong_rate_rise']:.0%})")
        rep.check(f"live {name} p95 latency", m["p95_s"] <= b["p95_s"] * tol["p95_ratio"],
                  f"{m['p95_s']:.0f}s (baseline {b['p95_s']:.0f}s, limit {tol['p95_ratio']}x)")
    return measured


def main(args) -> int:
    rep = Report()
    measured = demo(rep) if args.tier == "demo" else live(rep, args.processors.split(","), args.repeats)
    if args.update_baseline and measured:
        bl = _load_baseline()
        bl.setdefault("tolerances", DEFAULT_TOL)
        bl[args.tier] = measured
        bl[f"{args.tier}_updated"] = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        BASELINE.write_text(json.dumps(bl, indent=2) + "\n", encoding="utf-8")
        print(f"Baseline for '{args.tier}' written to {BASELINE.relative_to(config.ROOT)}. Commit it to make it official.")
    md = rep.markdown(f"Eval gate ({args.tier})")
    print("\n" + md)
    if os.environ.get("GITHUB_STEP_SUMMARY"):  # shows the table on the GitHub Actions run page
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fh:
            fh.write(md)
    return 1 if rep.failed and not args.update_baseline else 0
