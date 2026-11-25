"""Step 1-2: build the TAM with FindAll, then enrich every match with the Task API.

One FindAll run per targeted industry, so each industry gets its own match budget and large
horizontal companies cannot crowd out vertical ones. Matches are then cleaned: official
website only, exclude list applied, enriched industry must be a targeted one. Named seed
accounts from config are researched with the Task API and added if FindAll missed them.
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor

from . import config
from .basis import as_dict, basis_by_field, candidate_fields

TERMINAL = {"completed", "failed", "cancelled"}


def _wait(client, findall_id: str, poll_s: int, label: str) -> dict:
    while True:
        run = as_dict(client.beta.findall.retrieve(findall_id))
        st = run["status"]
        m = st.get("metrics") or {}
        print(f"  [{label}] {st['status']:<10} generated={m.get('generated_candidates_count')} "
              f"matched={m.get('matched_candidates_count')}")
        if st["status"] in TERMINAL:
            if st["status"] != "completed":
                print(f"  stopped: {st.get('termination_reason')}")
            return run
        time.sleep(poll_s)


def _objective(cfg: dict, industries: list[str] | None) -> str:
    fa = cfg["findall"]
    if not industries:
        return " ".join(fa.get("objective_any", fa["objective"]).split())
    opts = cfg["targeting"]["industry_options"]
    return " ".join(fa["objective"].format(industry="; ".join(" ".join(opts[i].split()) for i in industries)).split())


def plan(cfg: dict, industries: list[str] | None) -> tuple[list, bool]:
    """FindAll runs to make: one per industry, plus a horizontal run when every industry is targeted."""
    tg = cfg.get("targeting", {})
    if industries is None:
        industries = tg.get("industries", [])
    every = not industries or industries == ["all"]
    keys = config.all_industries(cfg) if every else industries
    groups = [[i] for i in keys] + ([None] if every and tg.get("include_horizontal", True) else [])
    return groups, every


def estimate(cfg: dict, n_runs: int) -> float:
    """Upper-bound FindAll + enrichment cost in USD, from config/pricing.yaml."""
    import yaml
    pr = yaml.safe_load((config.ROOT / "config" / "pricing.yaml").read_text())["parallel"]
    fa, en = cfg["findall"], cfg["enrichment"]
    f = pr["findall"][fa["generator"]]
    per_run = f["fixed"] / 1000 + fa["match_limit"] * (f["per_match"] + pr["task"][en["processor"]]) / 1000
    return n_runs * per_run


def _start(client, cfg: dict, industries: list[str] | None) -> str:
    fa, en = cfg["findall"], cfg["enrichment"]
    # Industry is a match condition, so FindAll filters on it with citations. Any funding stage.
    conds = config.match_conditions(cfg, industries)
    label = ",".join(industries) if industries else "any industry"
    print(f"Match conditions ({label}): " + ", ".join(c["name"] for c in conds))
    run = client.beta.findall.create(
        objective=_objective(cfg, industries),
        entity_type=fa["entity_type"],
        match_conditions=conds,
        generator=fa["generator"],
        match_limit=fa["match_limit"],
        exclude_list=fa.get("exclude_list") or None,
        metadata={"source": "parallel-gtm-engine", "industry": label[:100]},
    )
    fields = config.enrichment_fields(cfg)
    client.beta.findall.enrich(
        run.findall_id,
        processor=en["processor"],
        output_schema={"type": "json", "json_schema": config.enrichment_json_schema(fields)},
    )
    print(f"  FindAll run {run.findall_id} ({fa['generator']}, limit {fa['match_limit']}), "
          f"enrichment attached ({en['processor']}, {len(fields)} fields)")
    return run.findall_id


def build_tam(client, poll_s: int = 15, industries: list[str] | None = None) -> list[dict]:
    cfg = config.icp()
    groups, every = plan(cfg, industries)
    print(f"{len(groups)} FindAll run(s): " + ", ".join(g[0] if g else "horizontal" for g in groups)
          + f" · up to ~${estimate(cfg, len(groups)):.0f} for search + enrichment")
    ids = [_start(client, cfg, g) for g in groups]
    for fid, g in zip(ids, groups):
        _wait(client, fid, poll_s, g[0] if g else "horizontal")
    # Every industry targeted: keep all AI-native accounts, whatever industry they are tagged with.
    return collect(client, ids, poll_s, [] if every else [g[0] for g in groups])


def _parse(result: dict) -> list[dict]:
    accounts = []
    for c in result["candidates"]:
        if c["match_status"] != "matched":
            continue
        matches, enrich = candidate_fields(c)
        accounts.append({
            "candidate_id": c["candidate_id"],
            "name": c["name"],
            "url": c["url"],
            "description": c.get("description") or "",
            "match_conditions": matches,
            "fields": enrich,
            "basis": basis_by_field(c.get("basis")),
        })
    return accounts


def _website(acct: dict) -> str:
    """Official homepage: the enriched official_website first, then the candidate URL if it is not an aggregator."""
    return config.homepage(str(acct["fields"].get("official_website") or "")) or config.homepage(acct["url"])


def clean(accounts: list[dict], cfg: dict, industries: list[str] | None) -> list[dict]:
    """Official website only, exclude list applied, targeted industries only, one row per domain."""
    kept, seen = [], set()
    for a in accounts:
        if not a["fields"]:
            kept.append(a)  # enrichment still pending: keep for `pgtm tam --refresh`
            continue
        site = _website(a)
        if not site:
            print(f"  dropped {a['name']}: no official website found (source was {a['url']})")
            continue
        if a["url"] != site:
            a["source_url"] = a["url"]
        a["url"] = site
        ex = config.excluded(a["name"], site, cfg)
        if ex:
            print(f"  dropped {a['name']}: on exclude list ({ex})")
            continue
        ind = str(a["fields"].get("industry") or "").strip().lower()
        if industries and ind not in industries and not a.get("seeded"):
            print(f"  dropped {a['name']}: industry '{ind or 'unknown'}' is not targeted")
            continue
        d = config.domain(site)
        if d in seen:
            continue
        seen.add(d)
        kept.append(a)
    return kept


def _seed_one(client, seed: dict, cfg: dict) -> dict:
    fields = config.enrichment_fields(cfg)
    run = client.task_run.create(
        input={"company_name": seed["name"], "company_website": seed["url"]},
        processor=cfg["enrichment"]["processor"],
        task_spec={"output_schema": {"type": "json", "json_schema": config.enrichment_json_schema(fields)}},
        metadata={"account": seed["name"][:100], "source": "seed_account"},
    )
    res = as_dict(client.task_run.result(run.run_id, api_timeout=900))
    out = res["output"]
    content = out.get("content") if isinstance(out.get("content"), dict) else {}
    content.setdefault("industry", seed["industry"])
    return {
        "candidate_id": f"seed_{config.domain(seed['url'])}",
        "name": seed["name"],
        "url": seed["url"],
        "description": str(content.get("agent_product") or ""),
        "match_conditions": {},
        "fields": content,
        "basis": basis_by_field(out.get("basis")),
        "seeded": True,
        "seed_run_id": run.run_id,
    }


def add_seeds(client, accounts: list[dict], cfg: dict, industries: list[str] | None,
              previous: list[dict] | None = None) -> list[dict]:
    """Research named seed accounts that FindAll did not return, and add them.

    Seeds researched on an earlier run are reused, so `pgtm tam --refresh` does not pay again.
    Seeds use real company names, so they are skipped in --demo mode.
    """
    if config.DEMO:
        return accounts
    have = {config.domain(a["url"]) for a in accounts}
    reuse = {config.domain(a["url"]): a for a in previous or [] if a.get("seeded") and a.get("fields")}
    want = [s for s in config.seed_accounts(cfg, industries)
            if config.domain(s["url"]) not in have and not config.excluded(s["name"], s["url"], cfg)]
    accounts = accounts + [reuse[config.domain(s["url"])] for s in want if config.domain(s["url"]) in reuse]
    todo = [s for s in want if config.domain(s["url"]) not in reuse]
    if not todo:
        return accounts
    print(f"  researching {len(todo)} seed account(s) FindAll did not return: " + ", ".join(s["name"] for s in todo))
    with ThreadPoolExecutor(max_workers=5) as pool:
        seeded = list(pool.map(lambda s: _seed_one(client, s, cfg), todo))
    # A seed's official site can differ from the URL in config (getgc.ai -> gc.ai), so dedupe again after cleaning.
    return accounts + [a for a in clean(seeded, cfg, industries) if config.domain(a["url"]) not in have]


def collect(client, findall_ids, poll_s: int = 15, industries=None,
            max_wait_s: int | None = None) -> list[dict]:
    """Fetch matches from every run, waiting until enrichment has landed on all of them.

    FindAll can report `completed` before the enrichment Task runs finish; enrichment
    data appears in the result snapshot only once each task is done.
    """
    ids = [findall_ids] if isinstance(findall_ids, str) else list(findall_ids)
    cfg = config.icp()
    state = config.load_state()
    prev_ids = state.get("findall_ids") or ([state["findall_id"]] if state.get("findall_id") else [])
    prev = state.get("targeting") if prev_ids == ids else None
    if industries is None:
        industries = (prev or {}).get("industries", cfg.get("targeting", {}).get("industries", []))
    max_wait_s = cfg["enrichment"].get("max_wait_s", 1200) if max_wait_s is None else max_wait_s
    waited = 0
    while True:
        accounts = [a for fid in ids for a in _parse(as_dict(client.beta.findall.result(fid)))]
        done = sum(1 for a in accounts if a["fields"])
        print(f"  [enrich] {done}/{len(accounts)} matched accounts enriched")
        if done == len(accounts) or waited >= max_wait_s or poll_s == 0:
            break
        time.sleep(max(poll_s, 20))
        waited += max(poll_s, 20)
    if done < len(accounts):
        print(f"  {len(accounts) - done} account(s) still missing enrichment. Run `pgtm tam --refresh` "
              "in a few minutes to fetch them (no new search, no FindAll cost).")

    accounts = clean(accounts, cfg, industries)
    accounts = add_seeds(client, accounts, cfg, industries, previous=state.get("accounts") if prev_ids == ids else None)

    state.update({"findall_id": ids[0], "findall_ids": ids, "accounts": accounts,
                  "targeting": {"industries": industries}})
    config.save_state(state)
    print(f"Saved {len(accounts)} accounts")
    return accounts
