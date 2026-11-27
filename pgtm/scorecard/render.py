"""HTML for the PoC scorecard: tables, calibration, and accuracy-vs-cost scatter."""
from __future__ import annotations

import math
from datetime import date
from html import escape as e

from ..report import CSS


def _pareto(rows: list[dict]) -> set[str]:
    pts = [r for r in rows if r.get("cost_per_1k") is not None]
    keep = set()
    for r in pts:
        if not any(o is not r and o["cost_per_1k"] <= r["cost_per_1k"] and o["accuracy"] >= r["accuracy"]
                   and (o["cost_per_1k"] < r["cost_per_1k"] or o["accuracy"] > r["accuracy"]) for o in pts):
            keep.add(r["config"])
    return keep


def _scatter(rows: list[dict], xlabel: str) -> str:
    pts = [r for r in rows if r.get("cost_per_1k")]
    if not pts:
        return "<p class='sub'>Add prices in config/pricing.yaml to plot cost.</p>"
    W, H, L, B, T, R = 520, 300, 56, 44, 16, 110
    xs = [math.log10(r["cost_per_1k"]) for r in pts]
    x0, x1 = min(xs) - 0.35, max(xs) + 0.35          # pad so points never sit on the frame
    y0 = max(0.0, math.floor(min(r["accuracy"] for r in pts) * 10) / 10 - 0.1)
    sx = lambda v: L + (math.log10(v) - x0) / (x1 - x0) * (W - L - R)
    sy = lambda v: T + (1 - (v - y0) / (1 - y0)) * (H - T - B)
    front = _pareto(rows)
    g = []
    for tick in [0.5, 1, 2, 5, 10, 20, 50, 100, 200, 500, 1000]:
        if x0 <= math.log10(tick) <= x1:
            x = sx(tick)
            g.append(f'<line x1="{x:.1f}" y1="{T}" x2="{x:.1f}" y2="{H - B}" stroke="#eef0f3"/><text x="{x:.1f}" y="{H - B + 16}" font-size="11" text-anchor="middle" fill="#5b616e">${tick:g}</text>')
    y = y0
    while y <= 1.0001:
        yy = sy(y)
        g.append(f'<line x1="{L}" y1="{yy:.1f}" x2="{W - R}" y2="{yy:.1f}" stroke="#eef0f3"/><text x="{L - 8}" y="{yy + 4:.1f}" font-size="11" text-anchor="end" fill="#5b616e">{y:.0%}</text>')
        y += 0.1
    fp = sorted((r for r in pts if r["config"] in front), key=lambda r: r["cost_per_1k"])
    if len(fp) > 1:
        g.append('<polyline fill="none" stroke="#2f5bea" stroke-dasharray="4 3" stroke-width="1.5" points="'
                 + " ".join(f"{sx(r['cost_per_1k']):.1f},{sy(r['accuracy']):.1f}" for r in fp) + '"/>')
    for r in pts:
        on = r["config"] in front
        cx, cy = sx(r["cost_per_1k"]), sy(r["accuracy"])
        g.append(f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="5.5" fill="{"#2f5bea" if on else "#fff"}" stroke="#2f5bea" stroke-width="1.5"/>'
                 f'<text x="{cx + 9:.1f}" y="{cy + 4:.1f}" font-size="11" fill="#16181d">{e(r["config"])}</text>')
    g.append(f'<text x="{(L + W - R) / 2}" y="{H - 6}" font-size="11" text-anchor="middle" fill="#5b616e">{e(xlabel)} (log scale)</text>')
    return f'<svg viewBox="0 0 {W} {H}" width="100%" style="max-width:{W}px;background:#fff;border:1px solid var(--line);border-radius:10px">{"".join(g)}</svg>'


def _pct(v) -> str:
    return "–" if v is None else f"{v:.0%}"


def _lat(s: float) -> str:
    return f"{s:.2f}s" if s < 10 else f"{s / 60:.1f} min" if s >= 90 else f"{s:.0f}s"


FRONTIER = ' <span class="pill high">frontier</span>'


def _cost(v, missing: str = "–") -> str:
    return missing if v is None else "$" + format(v, "g")


def _enrich_row(r: dict, on_front: bool) -> str:
    sd = f" ± {r['accuracy_sd']:.0%}" if r["accuracy_sd"] else ""
    hi, lo = r["calibration"]["high"], r["calibration"]["low"]
    return (f'<tr><td><b>{e(r["config"])}</b>{FRONTIER if on_front else ""}</td>'
            f'<td class="n">{_pct(r["accuracy"])}{sd}</td><td class="n">{_pct(r["wrong_rate"])}</td>'
            f'<td class="n">{_pct(r["abstain_rate"])}</td><td class="n">{_pct(r["error_rate"])}</td>'
            f'<td class="n">{_pct(hi["acc"])} <small>(n={hi["n"]})</small></td>'
            f'<td class="n">{_pct(lo["acc"])} <small>(n={lo["n"]})</small></td>'
            f'<td class="n">{_lat(r["p50_s"])} / {_lat(r["p95_s"])}</td><td class="n">{_cost(r["cost_per_1k"])}</td></tr>')


def _search_row(r: dict, on_front: bool) -> str:
    return (f'<tr><td><b>{e(r["config"])}</b>{FRONTIER if on_front else ""}</td>'
            f'<td class="n">{_pct(r["accuracy"])}</td><td class="n">{_pct(r["error_rate"])}</td>'
            f'<td class="n">{_lat(r["p50_s"])} / {_lat(r["p95_s"])}</td><td class="n">{_cost(r["cost_per_1k"], "add price")}</td>'
            f'<td class="n">{(r.get("chars_p50") or 0) / 1000:.1f}K</td></tr>')


def render(res: dict) -> str:
    parts = []
    if res.get("demo"):
        parts.append('<div class="demo"><b>Demo data.</b> These numbers come from a simulated client so the harness can be '
                     'checked offline. They are not Parallel results. Run live with your own gold set.</div>')
    parts.append('<h1>PoC scorecard</h1><p class="sub">How I would run a customer evaluation: hold the harness constant, vary one '
                 f'setting, grade against a hand-verified gold set, and look for the cheapest configuration that is accurate enough.</p>'
                 f'<div class="meta">{date.today().isoformat()} · repeats per config: {res.get("repeats", 1)}</div>')
    if "enrichment" in res:
        rows = res["enrichment"]
        front = _pareto(rows)
        tr = "".join(_enrich_row(r, r["config"] in front) for r in rows)
        parts.append('<h2>Track A · Structured enrichment by Task API processor</h2>'
                     '<p class="sub">Field-level accuracy on the gold set. <b>Wrong</b> is a confident wrong value; <b>abstain</b> is '
                     '"Not Found". Parallel\'s guide rewards abstaining over guessing. <b>Calibration</b> asks whether fields '
                     'Basis marks high confidence are right more often than fields marked low.</p>'
                     '<div style="overflow-x:auto"><table><thead><tr><th>Config</th><th>Accuracy</th><th>Wrong</th><th>Abstain</th><th>Error</th>'
                     '<th>Acc. when high conf.</th><th>Acc. when low conf.</th><th>Latency p50 / p95</th><th>$ per 1K runs</th></tr></thead>'
                     f'<tbody>{tr}</tbody></table></div><h2 style="font-size:14px">Accuracy vs cost</h2>{_scatter(rows, "$ per 1,000 runs")}')
        best = max(rows, key=lambda r: r["accuracy"])
        cheap = [r for r in rows if r["config"] in front]
        parts.append(f'<div class="box" style="margin-top:14px"><p><b>Read-out.</b> Highest accuracy: {e(best["config"])} '
                     f'({_pct(best["accuracy"])}). Frontier configs (no cheaper option is more accurate): '
                     f'{e(", ".join(r["config"] for r in sorted(cheap, key=lambda r: r["cost_per_1k"] or 0)))}. '
                     'Recommendation to a customer: route high-stakes fields to the top config and bulk fields to the cheapest '
                     'frontier config, and send low-confidence fields to human review.</p></div>')
    if "search" in res:
        rows = res["search"]
        front = _pareto(rows)
        tr = "".join(_search_row(r, r["config"] in front) for r in rows)
        parts.append('<h2>Track B · Search retrieval by mode and provider</h2>'
                     '<p class="sub">Recall@5: share of questions where a returned excerpt contains the gold answer. This grades '
                     'retrieval only. For a final eval, add a fixed LLM answerer and judge, per Parallel\'s guide.</p>'
                     '<table><thead><tr><th>Config</th><th>Recall@5</th><th>Error</th><th>Latency p50 / p95</th><th>$ per 1K requests</th><th>Text returned (chars, median)</th></tr></thead>'
                     f'<tbody>{tr}</tbody></table><h2 style="font-size:14px">Recall vs cost</h2>{_scatter(rows, "$ per 1,000 requests")}')
    parts.append('<h2>Method</h2><div class="box"><p>Follows Parallel\'s "How to Eval Parallel Search": one variable changed at a time, '
                 'failures and timeouts counted in results, at least three repeats for a real eval, and results read as a Pareto '
                 'frontier of accuracy against cost and latency rather than a single winner.</p><p>Gold set for a live run: questions from real '
                 'workflows (my equity research and account research), answers verified by hand, including fresh facts that model '
                 'weights cannot know.</p></div>')
    return (f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>PoC scorecard · Parallel</title><style>{CSS}</style></head><body><div class="wrap">{"".join(parts)}'
            '<footer>Prices from config/pricing.yaml (Parallel pricing page, checked 2026-11-24).</footer></div></body></html>')
