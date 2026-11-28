"""pgtm: AI-native prospecting engine and PoC scorecard built on Parallel's APIs."""
from __future__ import annotations

import argparse

from . import alerts, brief, evalplan, report, research, score, signals, tam, verify
from .client import get_client


def main(argv: list[str] | None = None) -> None:
    import sys

    from . import tracing

    # Tracing is initialised in get_client(); the root span is a no-op until then, so start it lazily.
    tracing.init()
    with tracing.root_span(list(sys.argv[1:] if argv is None else argv)):
        _main(argv)


def _main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="pgtm", description=__doc__)
    p.add_argument("--demo", action="store_true", help="run offline on synthetic data (no API key, no cost)")
    p.add_argument("--workspace", help="named workspace: reads config/icp.<name>.yaml, writes out/<name>/ (e.g. fintech)")
    sub = p.add_subparsers(dest="cmd", required=True)
    def targeting(sp):
        sp.add_argument("--industry", help="comma list of industry keys from config/icp.yaml, e.g. legal,insurance; omit or \"all\" for every industry plus a horizontal run")
        return sp
    targeting(sub.add_parser("run", help="full pipeline: tam, score, verify, signals, brief, research, report"))
    tp = targeting(sub.add_parser("tam", help="FindAll + enrich: build the account list"))
    tp.add_argument("--refresh", action="store_true",
                    help="re-fetch results of the last FindAll run (picks up late enrichments; no new search, no FindAll cost)")
    sub.add_parser("score", help="score and rank accounts, write out/accounts.csv")
    sub.add_parser("verify", help="Search + Extract: double-check each top account's current web provider")
    sg = sub.add_parser("signals", help="Monitor: create monitors or pull events")
    sg.add_argument("action", choices=["create", "pull"])
    sub.add_parser("brief", help="Task API: cited briefs for the top accounts")
    sub.add_parser("research", help="Task API Deep Research: long cited report for the top 3")
    ep = sub.add_parser("evalplan", help="Task API: draft the eval plan (use case, criteria, gold questions) to agree with each top account before its eval starts")
    ep.add_argument("--account", help="one account by name (substring match); default: the top accounts")
    ep.add_argument("--top", type=int, help="how many top accounts (default: evalplan.top_n in config/icp.yaml)")
    ep.add_argument("--hard", action="store_true", help="harder questions (described not named, buried, two hops) for when a first set scores ~100%% everywhere")
    sub.add_parser("report", help="write out/report.html")
    al = sub.add_parser("alerts", help="pull new Monitor events, re-score, post a Slack digest (run daily)")
    al.add_argument("--dry-run", action="store_true", help="build the message without posting it")
    al.add_argument("--no-refresh", action="store_true", help="do not re-enrich lead fields affected by new events")
    sc = sub.add_parser("scorecard", help="PoC scorecard")
    sc.add_argument("track", choices=["enrichment", "search", "all"])
    sc.add_argument("--processors", default="lite,base,core")
    sc.add_argument("--modes", default="turbo,fast,basic,advanced")
    sc.add_argument("--competitors", default="", help="comma list: exa,tavily (needs EXA_API_KEY / TAVILY_API_KEY)")
    sc.add_argument("--repeats", type=int, default=1, help="Parallel's eval guide recommends 3+")
    gt = sub.add_parser("gate", help="eval regression gate: compare quality to scorecard/baseline.json, exit 1 on a drop (used in CI)")
    gt.add_argument("--tier", choices=["demo", "live"], default="demo", help="demo: offline, exact; live: real API, private gold set, tolerance bands")
    gt.add_argument("--processors", default="core", help="live tier: processors to check")
    gt.add_argument("--repeats", type=int, default=1, help="live tier: 1 on pull requests, 3 nightly")
    gt.add_argument("--update-baseline", action="store_true", help="save these results as the new baseline (commit the file)")
    kt = sub.add_parser("kit", help="harness kit the buyer runs: init from an eval plan, lock the settings and answers, run and report")
    kt.add_argument("action", choices=["init", "lock", "run"])
    kt.add_argument("folder", nargs="?", help="kit folder (lock, run), e.g. out/kits/legora-ab")
    kt.add_argument("--plan", help="init: eval plan folder, e.g. out/evalplans/legora-ab")
    kt.add_argument("--name", help="init: kit name (default: the plan's folder name)")
    od = sub.add_parser("outreach", help="Task API: draft a first email to the buyer at each top account (drafts only, never sent)")
    od.add_argument("--top", type=int, default=25)
    ap = sub.add_parser("app", help="write the demo app (out/<workspace>/app/): Parallel and Exa side by side")
    ap.add_argument("--share", action="store_true", help="mask every email, for a copy that leaves this machine")
    ex = sub.add_parser("exa", help="the same pipeline on Exa (Websets, Agent, Monitors) for a head-to-head")
    ex.add_argument("stage", nargs="?", default="all", choices=["all", "list", "brief", "research", "signals"])
    ft = sub.add_parser("fit", help="account-fit decision model: write labels to review, or export a Trajectory spec (offline, no API calls)")
    ft.add_argument("action", choices=["labels", "export", "demo"])
    ft.add_argument("--port", type=int, default=8766, help="demo: local port")
    ft.add_argument("--model", default="pgtm-account-fit", help="demo: Trajectory model slug to call")
    ft.add_argument("--as-of", help="date the profiles and rule tiers are computed for (YYYY-MM-DD, default today)")
    ft.add_argument("--rule-weight", type=float, default=0.8, help="export: probability on the rule tier when no human label exists")
    ft.add_argument("--test-share", type=float, default=0.2, help="export: share of accounts held out for evaluation")
    a = p.parse_args(argv)
    from . import config as _cfg
    _cfg.use_workspace(a.workspace)
    if a.cmd == "kit" and a.action in ("init", "lock"):  # no API calls, so no client needed
        from . import config, kit
        config.use_demo(a.demo)
        kit.main(None, a)
        return
    if a.cmd == "fit":  # offline: reads saved state only
        from . import config, fit
        config.use_demo(a.demo)
        fit.main(a)
        return
    if a.cmd == "app":
        from . import app, config
        config.use_demo(a.demo)
        app.build(share=a.share)
        return
    if a.cmd == "exa":
        from . import config, exa_engine
        config.use_demo(a.demo)
        print("Mode: LIVE (Exa API, " + str(config.OUT_DIR) + ")")
        exa_engine.run(a.stage)
        return
    if a.cmd == "gate":  # picks its own client per tier
        from . import gate
        raise SystemExit(gate.main(a))
    from . import config
    config.use_demo(a.demo)
    client = get_client(a.demo)
    print("Mode: DEMO (fictional data, out/demo/)" if a.demo else "Mode: LIVE (Parallel API, out/)")

    if a.cmd in ("run", "tam"):
        ind = [x.strip() for x in a.industry.split(",")] if a.industry else None
        if getattr(a, "refresh", False):
            st = config.load_state()
            ids = st.get("findall_ids") or ([st["findall_id"]] if st.get("findall_id") else [])
            if not ids:
                raise SystemExit("No previous FindAll run to refresh. Run `pgtm run` first.")
            print(f"Refreshing results of {', '.join(ids)}"); tam.collect(client, ids, poll_s=0 if a.demo else 15)
        else:
            print("1/7 FindAll + enrich (Task API)"); tam.build_tam(client, poll_s=0 if a.demo else 15, industries=ind)
    if a.cmd in ("run", "score"):
        print("2/7 Score"); score.score_all()
    if a.cmd in ("run", "verify"):
        print("3/7 Search + Extract: verify current provider"); verify.verify_providers(client); score.score_all()
    if a.cmd == "run" or (a.cmd == "signals" and a.action == "create"):
        print("4/7 Monitors"); signals.create_monitors(client)
    if a.cmd == "run" or (a.cmd == "signals" and a.action == "pull"):
        print("5/7 Pull signals and re-score"); signals.pull_events(client); score.score_all()
    if a.cmd in ("run", "brief"):
        print("6/7 Briefs (Task API)"); brief.write_briefs(client)
    if a.cmd in ("run", "research"):
        print("7/7 Deep Research (Task API)"); research.deep_research(client)
    if a.cmd == "kit":
        from . import kit
        kit.main(client, a)
    if a.cmd == "outreach":
        from . import outreach
        print("Outreach drafts (Task API)"); outreach.draft(client, top_n=a.top)
    if a.cmd == "evalplan":
        print("Eval plans (Task API)"); evalplan.write_plans(client, account=a.account, top_n=a.top, hard=a.hard)
    if a.cmd in ("run", "report"):
        print("Report ->", report.write(a.demo))
    if a.cmd == "alerts":
        alerts.run(client, dry_run=a.dry_run, demo=a.demo, no_refresh=a.no_refresh)
        print("Report ->", report.write(a.demo))
    if a.cmd == "scorecard":
        from .scorecard import run as sc_run
        print("Scorecard ->", sc_run.main(client, a))


if __name__ == "__main__":
    main()
