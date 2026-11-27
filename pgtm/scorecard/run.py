"""PoC scorecard, following Parallel's guide "How to Eval Parallel Search".

Track A (enrichment): one fixed schema, run on several Task API processors, graded
field by field against a gold set you verified by hand. Measures accuracy, how often
the processor abstains ('Not Found') instead of guessing, calibration of Basis
confidence, latency and cost.

Track B (search): the same questions across Search API modes and, optionally, Exa and
Tavily. Retrieval is graded as answer-in-excerpts recall: does any returned excerpt
contain the gold answer? That is a retrieval proxy. Parallel's guide recommends adding
an end-to-end LLM-judged answer for the final eval; see README.
"""
from __future__ import annotations

import json
import os
import re
import statistics as st
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .. import config
from ..basis import as_dict, basis_by_field
from . import render

HERE = config.ROOT / "scorecard"
ABSTAIN = {"not found", "unknown", "n/a", ""}


def _norm(s) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(s or "").lower()).strip()


def found(answers, text: str) -> bool:
    """Does any acceptable answer appear in the text as whole words? ("7" must not match "2017".)
    A bare number like "7" or "500" is skipped when the buyer also gave a worded form ("7 percent"),
    because a bare number turns up in almost any long page by chance."""
    answers = answers if isinstance(answers, list) else [answers]
    pct = lambda x: _norm(str(x).replace("%", " percent "))  # "7%" and "7 percent" are the same answer
    norm = [pct(a) for a in answers if pct(a)]
    worded = [a for a in norm if not a.replace(" ", "").isdigit()]
    t = f" {pct(text)} "
    return any(f" {a} " in t for a in (worded or norm))


def _match(got, want) -> bool:
    """`want` may be a list of acceptable answers (e.g. a company with two listed HQs): any one counts."""
    if isinstance(want, list):
        return any(_match(got, w) for w in want)
    g, w = _norm(got), _norm(want)
    return bool(g) and bool(w) and (g == w or w in g or g in w)


def _load(name: str, which: str = "auto") -> list[dict]:
    """which: 'auto' (your real file if present, else the example), 'real' or 'example'."""
    real, example = HERE / name, HERE / name.replace(".jsonl", ".example.jsonl")
    if which == "real" and not real.exists():
        raise FileNotFoundError(real)
    path = example if which == "example" else real if real.exists() else example
    return read_gold(path)


def read_gold(path: Path) -> list[dict]:
    """Read a gold JSONL file, dropping rows that have no answer yet."""
    rows = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
    # A blank answer would match every excerpt, so rows the buyer has not answered yet are skipped.
    kept = [r for r in rows if str(r.get("answer", "x")).strip() and all(str(v).strip() and v != [] for v in (r.get("expected") or {"_": "x"}).values())]
    skipped = len(rows) - len(kept)
    print(f"  gold set: {path.name} ({len(kept)} rows" + (f", {skipped} without an answer skipped)" if skipped else ")"))
    rows = kept
    if not rows:
        raise SystemExit(f"{path.name} has no answered rows. Fill in the answers first.")
    return rows


def _timed(client, key: str, fn):
    t0 = time.perf_counter()
    out = fn()
    dt = time.perf_counter() - t0
    if getattr(client, "is_demo", False):
        dt = client.latency(key)
    return out, dt


def _retryable(ex: Exception) -> bool:
    """Rate limits and server errors are the harness's problem, not a wrong answer: retry them."""
    code = getattr(getattr(ex, "response", None), "status_code", None) or getattr(ex, "status_code", None)
    return code == 429 or (isinstance(code, int) and code >= 500) or "429" in str(ex) or "Too Many Requests" in str(ex)


def _with_retry(client, key: str, fn, tries: int = 6):
    """Run fn, retrying rate limits with backoff. Latency is the successful attempt only, not the waiting."""
    for i in range(tries):
        try:
            return _timed(client, key, fn)
        except Exception as ex:
            if i == tries - 1 or not _retryable(ex):
                raise
            time.sleep(min(30, 2 ** i))


def _pct(xs: list[float], q: float) -> float:
    if not xs:
        return 0.0
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(q * (len(xs) - 1))))]


# ---------------------------------------------------------------- Track A
def enrichment(client, processors: list[str], repeats: int, gold: list[dict] | None = None) -> list[dict]:
    gold = gold if gold is not None else _load("gold_enrichment.jsonl")
    fields = sorted({k for r in gold for k in r["expected"]})
    schema = {"type": "object", "additionalProperties": False, "required": fields,
              "properties": {k: {"type": "string", "description": f"{k.replace('_', ' ')}. Return 'Not Found' if you cannot verify it."} for k in fields}}
    price = config.pricing()["parallel"]["task"]
    out = []
    for proc in processors:
        accs, lats, cells = [], [], []
        for rep in range(repeats):
            def one(row):
                def call():
                    run = client.task_run.create(input=row["input"], processor=proc,
                                                 task_spec={"output_schema": {"type": "json", "json_schema": schema}},
                                                 metadata={"eval": "scorecard", "id": row["id"]})
                    return as_dict(client.task_run.result(run.run_id, api_timeout=900))
                try:
                    res, dt = _timed(client, f"task:{proc}", call)
                except Exception as ex:  # failures count against the run (guide: grade failures too)
                    return row, None, 0.0, str(ex)
                return row, res, dt, None
            with ThreadPoolExecutor(max_workers=8) as pool:
                results = list(pool.map(one, gold))
            right = total = 0
            for row, res, dt, err in results:
                lats.append(dt)
                content = (res or {}).get("output", {}).get("content") or {}
                basis = basis_by_field((res or {}).get("output", {}).get("basis"))
                for k, want in row["expected"].items():
                    got = content.get(k, "")
                    verdict = "error" if err else "abstain" if _norm(got) in ABSTAIN else "right" if _match(got, want) else "wrong"
                    conf = basis.get(k, {}).get("confidence", "missing")
                    cells.append({"id": row["id"], "field": k, "want": want, "got": got, "verdict": verdict, "confidence": conf, "rep": rep})
                    total += 1
                    right += verdict == "right"
            accs.append(right / total if total else 0)
        n = len(cells)
        calib = {}
        for c in ("high", "medium", "low"):
            sub = [x for x in cells if x["confidence"] == c and x["verdict"] in ("right", "wrong")]
            calib[c] = {"n": len(sub), "acc": (sum(x["verdict"] == "right" for x in sub) / len(sub)) if sub else None}
        out.append({
            "config": f"task:{proc}", "processor": proc,
            "accuracy": st.mean(accs), "accuracy_sd": st.pstdev(accs) if len(accs) > 1 else 0.0,
            "wrong_rate": sum(x["verdict"] == "wrong" for x in cells) / n,
            "abstain_rate": sum(x["verdict"] == "abstain" for x in cells) / n,
            "error_rate": sum(x["verdict"] == "error" for x in cells) / n,
            "p50_s": _pct(lats, .5), "p95_s": _pct(lats, .95),
            "cost_per_1k": price.get(proc), "calibration": calib, "cells": cells,
        })
        print(f"  task:{proc:<6} acc {out[-1]['accuracy']:.0%}  wrong {out[-1]['wrong_rate']:.0%}  p50 {out[-1]['p50_s']:.0f}s")
    return out


# ---------------------------------------------------------------- Track B
def _exa(q: str, k: int, opts: dict | None = None) -> list[str]:
    """contents 'highlights' (default): the passages that match the question, like Parallel's excerpts and
    Tavily's content. 'text': the start of each page, which misses facts deep inside long documents."""
    import httpx
    opts = opts or {}
    contents = ({"text": {"maxCharacters": int(opts.get("max_characters", 3000))}} if opts.get("contents") == "text"
                else {"highlights": {"query": q, "numSentences": int(opts.get("sentences", 6)), "highlightsPerUrl": int(opts.get("per_url", 4))}})
    r = httpx.post("https://api.exa.ai/search", timeout=60, headers={"x-api-key": os.environ["EXA_API_KEY"]},
                   json={"query": q, "numResults": k, "contents": contents})
    r.raise_for_status()
    return [(x.get("title") or "") + " " + (x.get("text") or " ".join(x.get("highlights") or [])) for x in r.json().get("results", [])]


def _tavily(q: str, k: int, opts: dict | None = None) -> list[str]:
    import httpx
    opts = opts or {}
    r = httpx.post("https://api.tavily.com/search", timeout=60, headers={"Authorization": f"Bearer {os.environ['TAVILY_API_KEY']}"},
                   json={"query": q, "max_results": k, "search_depth": opts.get("search_depth", "advanced")})
    r.raise_for_status()
    return [(x.get("title") or "") + " " + (x.get("content") or "") for x in r.json().get("results", [])]


COMPETITORS = {"exa": (_exa, "EXA_API_KEY", "exa_search"), "tavily": (_tavily, "TAVILY_API_KEY", "tavily_advanced")}
# Requests in flight at once, per vendor. Exa's default rate limit rejected half the calls at 8.
CONCURRENCY = {"exa": 2, "tavily": 4}


def search(client, modes: list[str], competitors: list[str], repeats: int, k: int = 5, gold: list[dict] | None = None,
           question_only: bool = False, vendor_settings: dict | None = None) -> list[dict]:
    """question_only: every setup gets just the question text (no hand-written queries), so no vendor gets extra hints."""
    gold = gold if gold is not None else _load("gold_search.jsonl")
    prices = config.pricing()
    configs = [(f"parallel:{m}", m) for m in modes]
    for c in competitors:
        if getattr(client, "is_demo", False):
            print(f"  skipping {c} in demo mode")
        elif not os.environ.get(COMPETITORS[c][1]):
            print(f"  skipping {c}: set {COMPETITORS[c][1]}")
        else:
            configs.append((c, None))
    out = []
    for name, mode in configs:
        recalls, lats, cells = [], [], []
        for rep in range(repeats):
            def one(row):
                if mode:
                    if getattr(client, "is_demo", False):
                        client._demo_answer = row["answer"][0] if isinstance(row["answer"], list) else row["answer"]  # demo only: lets the fake index "contain" the answer
                    fn = lambda: [" ".join(r.excerpts) for r in client.search(
                        objective=row["problem"], search_queries=([row["problem"][:200]] if question_only else row.get("search_queries") or [row["problem"][:200]]),
                        mode=mode, advanced_settings={"max_results": k}).results]
                    key = f"search:{mode}"
                else:
                    fn, key = (lambda: COMPETITORS[name][0](row["problem"], k, (vendor_settings or {}).get(name))), name
                try:
                    texts, dt = _with_retry(client, key, fn)
                except Exception as ex:
                    return row, [], 0.0, str(ex)
                return row, texts, dt, None
            # sequential in demo so the demo answer hook stays correct; concurrent live
            if getattr(client, "is_demo", False):
                results = [one(r) for r in gold]
            else:
                with ThreadPoolExecutor(max_workers=CONCURRENCY.get(name, 8)) as pool:
                    results = list(pool.map(one, gold))
            hits = 0
            for row, texts, dt, err in results:
                hit = any(found(row["answer"], t) for t in texts)
                hits += hit
                lats.append(dt)
                cells.append({"id": row["id"], "hit": hit, "error": err, "rep": rep, "chars": sum(len(t) for t in texts)})
            recalls.append(hits / len(gold))
        cost = prices["parallel"]["search"].get(mode) if mode else prices["competitors"].get(COMPETITORS[name][2])
        out.append({"config": name, "accuracy": st.mean(recalls), "accuracy_sd": st.pstdev(recalls) if len(recalls) > 1 else 0.0,
                    "error_rate": sum(1 for c in cells if c["error"]) / len(cells),
                    "p50_s": _pct(lats, .5), "p95_s": _pct(lats, .95), "cost_per_1k": cost, "cells": cells,
                    "chars_p50": _pct([c["chars"] for c in cells if not c["error"]], .5)})
        print(f"  {name:<18} recall@{k} {out[-1]['accuracy']:.0%}  p50 {out[-1]['p50_s']:.2f}s")
    return out


def main(client, args) -> str:
    res = {"demo": bool(getattr(client, "is_demo", False)), "repeats": args.repeats}
    if args.track in ("enrichment", "all"):
        print("Track A: enrichment")
        res["enrichment"] = enrichment(client, args.processors.split(","), args.repeats)
    if args.track in ("search", "all"):
        print("Track B: search")
        res["search"] = search(client, args.modes.split(","), [c for c in args.competitors.split(",") if c], args.repeats)
    config.OUT_DIR.mkdir(parents=True, exist_ok=True)
    (config.OUT_DIR / "scorecard.json").write_text(json.dumps(res, indent=2, default=str), encoding="utf-8")
    path = config.OUT_DIR / "scorecard.html"
    path.write_text(render.render(res), encoding="utf-8")
    return str(path)
