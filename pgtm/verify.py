"""Step 3b: double-check the riskiest field with Search + Extract.

`current_web_provider` decides the sales motion (displacement, build vs buy, or
greenfield), so a wrong value sends the wrong pitch. For each top account this step:
  1. Search API: find pages where the company talks about its search or retrieval stack.
  2. Extract API: read those pages in full, focused on the same objective.
  3. Look for competitor names in the extracted text and keep the exact quotes.
Search and Extract share one session_id, so Parallel treats them as one research task.
"""
from __future__ import annotations

import re

from . import config
from .basis import as_dict


def _quotes(text: str, names: list[str], width: int = 160) -> list[tuple[str, str]]:
    out = []
    for n in names:
        for m in re.finditer(r"(?<![\w.])" + re.escape(n) + r"(?![\w])", text, flags=re.I):  # whole word; "exa" must not match "example"
            a, b = max(0, m.start() - width // 2), min(len(text), m.end() + width // 2)
            out.append((n, " ".join(text[a:b].split())))
            break
    return out


def verify_providers(client, top_n: int | None = None) -> int:
    cfg, state = config.icp(), config.load_state()
    vcfg = cfg.get("verify", {})
    names = cfg["scoring"]["competitors"]
    accounts = (state.get("accounts") or [])[: top_n or vcfg.get("top_n", 10)]
    changed = 0
    for a in accounts:
        objective = (f"Find evidence of which web search, retrieval or crawling provider {a['name']} ({a['url']}) "
                     f"uses inside its AI product, e.g. engineering blog posts, docs, job posts or integration pages.")
        queries = [f"{a['name']} web search API", f"{a['name']} engineering blog retrieval", f"{a['name']} search infrastructure"]
        s = as_dict(client.search(objective=objective, search_queries=queries, mode=vcfg.get("search_mode", "advanced"),
                                  advanced_settings={"max_results": vcfg.get("max_results", 8)}))
        urls = [r["url"] for r in s["results"]][: vcfg.get("extract_top", 3)]
        ex = as_dict(client.extract(urls=urls, objective=objective, search_queries=queries,
                                    session_id=s["session_id"])) if urls else {"results": []}
        found = []
        for r in ex["results"]:
            text = (r.get("full_content") or "") + " " + " ".join(r.get("excerpts") or [])
            found += [{"provider": n, "url": r["url"], "quote": q} for n, q in _quotes(text, names)]
        a["provider_check"] = {"search_id": s.get("search_id"), "urls_read": urls, "evidence": found}
        if found:
            providers = sorted({f["provider"] for f in found}, key=str.lower)
            b = a["basis"].setdefault("current_web_provider", {"confidence": "missing", "reasoning": "", "citations": []})
            prev = str(a["fields"].get("current_web_provider", ""))
            if not any(p.lower() in prev.lower() for p in providers):
                a["fields"]["current_web_provider"] = ", ".join(p.title() if p.islower() else p for p in providers) + " (verified)"
            b["confidence"] = "high"
            b["reasoning"] = "Confirmed by Search + Extract: " + "; ".join(f["quote"][:120] for f in found[:2])
            b["citations"] = [{"url": f["url"], "title": f["url"], "excerpts": [f["quote"]]} for f in found[:3]] + b["citations"]
            changed += 1
        print(f"  {a['name']}: read {len(urls)} page(s), {len(found)} provider mention(s)")
    config.save_state(state)
    return changed
