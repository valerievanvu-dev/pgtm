"""Account-fit decision model: turn a saved run into a Trajectory decision spec.

Offline only: reads out/<workspace>/state.json, writes files, and calls no API (no Parallel, Exa or
Trajectory credits). The model sees an account profile built from research already paid for and
returns probabilities for tier A, B or C. Trajectory trains those probabilities against our labels
with Brier loss (RLCD), so the output is a calibrated fit score, not just a class.

Labels come from two places:
- the rule tier from score.py, as a soft label (default 0.8 on the rule tier), because the rules
  are a heuristic, not ground truth;
- your corrections in out/<workspace>/fit_labels.csv, as hard labels. These are what let the
  model beat the rules, so review that file before training.

Commands:
  pgtm [--workspace W] fit labels    write or refresh fit_labels.csv for review
  pgtm [--workspace W] fit export    write the spec folder: tasks.jsonl, spec/, trajectory_fit.py
"""
from __future__ import annotations

import csv
import hashlib
import json
import re
import shutil
from datetime import date
from pathlib import Path

from . import config, score

CHOICES = ["A", "B", "C"]
TEMPLATES = Path(__file__).resolve().parent / "fit_spec"

# Contact details never go to the model: they say nothing about fit and are personal data.
HIDDEN_FIELDS = {"technical_buyer_name", "technical_buyer_profile_url",
                 "backup_contact_name", "backup_contact_title", "backup_contact_profile_url"}
# The title is useful; its evidence is usually the person's name and profile link, so it is not shown.
NO_EXCERPT_FIELDS = {"technical_buyer_title"}
PERSON_LINK = re.compile(r"\(?https?://(?:[a-z]+\.)?(?:linkedin\.com/in|x\.com|twitter\.com)/[^\s)\]\"|]*\)?", re.I)
MAX_EXCERPT = 240


def _clean(text: str) -> str:
    """One line, personal profile links removed, capped."""
    return " ".join(PERSON_LINK.sub("", str(text or "")).split())[:MAX_EXCERPT]
MAX_SIGNALS = 5


def labels_path() -> Path:
    return config.OUT_DIR / "fit_labels.csv"


def instructions(cfg: dict) -> str:
    """What 'fit' means, written from the ICP config so a retargeted workspace retrains on its own ICP."""
    s = cfg["scoring"]
    objective = " ".join(str(cfg["findall"].get("objective_any") or cfg["findall"]["objective"]).split())
    return (
        "You qualify sales accounts for a company that sells web search and web research APIs to teams "
        "building AI agents.\n\n"
        f"Target profile: {objective}\n\n"
        "Strong signs of fit: a core use of web data in the product ("
        + ", ".join(s["core_use_cases"]) + "); a named web-data provider in place that could be displaced ("
        + ", ".join(s["competitors"]) + ") or an in-house crawler; funding in the last "
        f"{s['funding_window_months']} months; open AI or agent engineering roles; a described agent product; "
        "recent buying signals. Weigh each fact by its stated confidence: a low-confidence claim is weak evidence.\n\n"
        "Choose one tier:\n"
        "A = strong fit, contact this quarter.\n"
        "B = possible fit, nurture and re-check later.\n"
        "C = poor fit, do not pursue."
    )


def profile(acct: dict, as_of: date) -> str:
    """The account as the model sees it: research facts with confidence and a short excerpt. No score, no tier."""
    f, basis = acct.get("fields") or {}, acct.get("basis") or {}
    lines = [f"Today's date: {as_of.isoformat()}", f"Company: {acct['name']}", f"Website: {acct['url']}"]
    if acct.get("description"):
        lines.append(f"Description: {acct['description']}")
    lines.append("\nResearch fields (value | confidence | evidence):")
    for k, v in f.items():
        if k in HIDDEN_FIELDS:
            continue
        b = basis.get(k) or {}
        excerpt = "" if k in NO_EXCERPT_FIELDS else _clean(
            next((e for c in b.get("citations") or [] for e in c.get("excerpts") or [] if e), ""))
        lines.append(f"- {k}: {v} | {b.get('confidence', 'missing')}" + (f" | \"{excerpt}\"" if excerpt else ""))
    mc = acct.get("match_conditions") or {}
    if mc:
        lines.append("\nMatch conditions:")
        lines += [f"- {k}: {'met' if v.get('is_matched') else 'not met'}" for k, v in mc.items()]
    ev = (acct.get("provider_check") or {}).get("evidence") or []
    if ev:
        lines.append("\nWeb provider evidence from the company's own pages:")
        lines += [f"- {e.get('provider')}: \"{_clean(e.get('quote', ''))}\"" for e in ev[:3]]
    sigs = acct.get("signals") or []
    if sigs:
        lines.append(f"\nRecent signals ({len(sigs)}):")
        for s in sigs[:MAX_SIGNALS]:
            when = s.get("event_date") or s.get("date") or ""
            lines.append(f"- {s.get('signal_type', 'event')} {when}: {_clean(s.get('summary', ''))}")
    return "\n".join(lines)


def soft_label(tier: str, weight: float) -> list[float]:
    """Rule tier gets `weight`; the rest is split evenly. Sums to 1."""
    rest = round((1 - weight) / (len(CHOICES) - 1), 6)
    vec = [weight if c == tier else rest for c in CHOICES]
    vec[CHOICES.index(tier)] = round(1 - rest * (len(CHOICES) - 1), 6)
    return vec


def hard_label(tier: str) -> list[float]:
    return [1.0 if c == tier else 0.0 for c in CHOICES]


def split_for(key: str, test_share: float) -> str:
    h = int(hashlib.sha256(key.encode()).hexdigest()[:8], 16) / 0xFFFFFFFF
    return "test" if h < test_share else "train"


def _key(acct: dict) -> str:
    return config.domain(acct["url"]) or acct["name"].strip().lower()


def read_labels() -> dict[str, dict]:
    p = labels_path()
    if not p.exists():
        return {}
    with open(p, newline="", encoding="utf-8") as fh:
        return {r["domain"]: r for r in csv.DictReader(fh) if r.get("domain")}


def _scored(cfg: dict, as_of: date) -> list[dict]:
    state = config.load_state()
    if not state.get("accounts"):
        raise SystemExit(f"No accounts in {config.STATE_FILE}. Run the pipeline (or copy a saved run there) first.")
    accts = [a for a in state["accounts"] if a.get("fields")]
    return [score.score_account(a, cfg["scoring"], today=as_of) for a in accts]


def write_labels(as_of: date | None = None) -> Path:
    """Write fit_labels.csv with the rule tier filled in. Keeps any label or note you already wrote."""
    cfg, as_of = config.icp(), as_of or date.today()
    old = read_labels()
    rows = []
    for a in sorted(_scored(cfg, as_of), key=lambda a: -a["score"]):
        k = _key(a)
        prev = old.get(k, {})
        rows.append({"domain": k, "name": a["name"], "rule_tier": a["tier"], "rule_score": a["score"],
                     "label": prev.get("label", ""), "note": prev.get("note", ""),
                     "company_type": a["fields"].get("company_type", ""),
                     "why": "; ".join(f"{k} {v['points']}/{v['max']} ({v['why']})" for k, v in a["score_parts"].items())
                            + (f"; signals +{a['signal_bonus']}" if a.get("signal_bonus") else ""),
                     "agent_product": str(a["fields"].get("agent_product", ""))[:160]})
    p = labels_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]) if rows else ["domain"])
        w.writeheader()
        w.writerows(rows)
    return p


def build_examples(accounts: list[dict], labels: dict[str, dict], cfg: dict, as_of: date,
                   rule_weight: float = 0.8, test_share: float = 0.2) -> list[dict]:
    """One example per account: id, split, input text, label vector and where the label came from."""
    out = []
    for a in accounts:
        k = _key(a)
        human = str(labels.get(k, {}).get("label", "")).strip().upper()
        if human == "SKIP":
            continue
        if human and human not in CHOICES:
            raise SystemExit(f"fit_labels.csv: {k} has label '{human}'; use A, B, C, SKIP or leave it blank")
        tier = human or score.score_account(a, cfg["scoring"], today=as_of)["tier"]
        out.append({
            "id": "fit-" + "".join(ch if ch.isalnum() else "-" for ch in k)[:80],
            "split": split_for(k, test_share),
            "input": profile(a, as_of),
            "label": hard_label(tier) if human else soft_label(tier, rule_weight),
            "label_tier": tier,
            "label_source": "human" if human else "rule",
        })
    # A spec needs both splits; with few accounts the hash can put everything on one side.
    for need, other in (("test", "train"), ("train", "test")):
        if out and not any(e["split"] == need for e in out) and sum(e["split"] == other for e in out) > 1:
            out[-1 if need == "test" else 0]["split"] = need
    return out


def export(out_dir: Path | None = None, as_of: date | None = None, rule_weight: float = 0.8,
           test_share: float = 0.2) -> Path:
    cfg, as_of = config.icp(), as_of or date.today()
    state = config.load_state()
    accounts = [a for a in state.get("accounts") or [] if a.get("fields")]
    if not accounts:
        raise SystemExit(f"No enriched accounts in {config.STATE_FILE}.")
    examples = build_examples(accounts, read_labels(), cfg, as_of, rule_weight, test_share)
    out_dir = out_dir or config.OUT_DIR / "trajectory" / "fit"
    (out_dir / "spec").mkdir(parents=True, exist_ok=True)
    for name in ("harness.py", "Dockerfile"):
        shutil.copy(TEMPLATES / name, out_dir / "spec" / name)
    shutil.copy(TEMPLATES / "trajectory_fit.py", out_dir / "trajectory_fit.py")
    with open(out_dir / "tasks.jsonl", "w", encoding="utf-8") as fh:
        for e in examples:
            fh.write(json.dumps(e) + "\n")
    ws = config.WORKSPACE or "default"
    meta = {"spec_name": f"pgtm account fit {ws}" + (" demo" if config.DEMO else ""),
            "instructions": instructions(cfg), "choices": CHOICES, "as_of": as_of.isoformat(),
            "rule_weight": rule_weight, "demo": config.DEMO}
    (out_dir / "spec_meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return out_dir


def summary(out_dir: Path) -> str:
    rows = [json.loads(line) for line in (out_dir / "tasks.jsonl").read_text(encoding="utf-8").splitlines() if line]
    def count(split):
        r = [e for e in rows if e["split"] == split]
        tiers = " ".join(f"{t}={sum(e['label_tier'] == t for e in r)}" for t in CHOICES)
        human = sum(e["label_source"] == "human" for e in r)
        return f"  {split}: {len(r)} tasks ({tiers}; {human} human-labelled)"
    return "\n".join([f"Wrote {out_dir}", count("train"), count("test")])


def main(a) -> None:
    as_of = date.fromisoformat(a.as_of) if getattr(a, "as_of", None) else None
    if a.action == "labels":
        p = write_labels(as_of)
        print(f"Wrote {p}\nFill the 'label' column with A, B or C where the rule tier is wrong (SKIP drops a row), "
              "then run `pgtm fit export`.")
        return
    if config.DEMO:
        print("Demo data is fictional: use this export to test the harness on Trajectory, not to train a real model.")
    out = export(as_of=as_of, rule_weight=a.rule_weight, test_share=a.test_share)
    print(summary(out))
    if not any(r.get("label") for r in read_labels().values()):
        print("No human labels yet: the model can only learn the rules. Run `pgtm fit labels` and correct some rows.")
    print(f"Next: cd {out} && python trajectory_fit.py upload   (needs TRAJECTORY_API_KEY and TRAJECTORY_AGENT_ID)")
