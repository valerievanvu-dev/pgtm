"""Render the ranked account list as a single self-contained HTML page."""
from __future__ import annotations

from datetime import date
from html import escape as e

from . import config

CSS = """
:root{--ink:#16181d;--muted:#5b616e;--line:#e4e6ea;--bg:#fbfbfa;--card:#fff;--acc:#2f5bea;--a:#137a4b;--b:#a86b00;--c:#8a8f98;
--hi:#137a4b;--md:#a86b00;--lo:#c2410c}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.5 ui-sans-serif,-apple-system,"Segoe UI",Inter,sans-serif}
.wrap{max-width:1120px;margin:0 auto;padding:40px 28px 80px}
.demo{background:#fff7e6;border:1px solid #f1d39a;color:#7a4b00;padding:10px 14px;border-radius:8px;margin-bottom:24px;font-size:13px}
h1{font-size:28px;letter-spacing:-.02em;margin:0 0 6px}h2{font-size:17px;margin:40px 0 12px;letter-spacing:-.01em}
.sub{color:var(--muted);margin:0}.meta{color:var(--muted);font-size:12px;margin-top:6px;font-family:ui-monospace,Menlo,monospace}
.stats{display:grid;grid-template-columns:repeat(5,1fr);gap:12px;margin:28px 0}
.stat{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 16px}
.stat b{display:block;font-size:24px;letter-spacing:-.02em}.stat span{color:var(--muted);font-size:12px}
.pipe{display:flex;gap:8px;flex-wrap:wrap;margin:4px 0 8px}
.step{flex:1;min-width:150px;background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 14px}
.step small{color:var(--acc);font-weight:600;font-size:11px;text-transform:uppercase;letter-spacing:.06em}
.step div{font-weight:600;margin:2px 0}.step p{margin:0;color:var(--muted);font-size:12px}
table{width:100%;border-collapse:collapse;background:var(--card);border:1px solid var(--line);border-radius:10px;overflow:hidden}
th,td{text-align:left;padding:10px 12px;border-bottom:1px solid var(--line);vertical-align:top}
th{font-size:11px;text-transform:uppercase;letter-spacing:.05em;color:var(--muted);background:#f6f7f8}
tr:last-child td{border-bottom:0}td.n{font-variant-numeric:tabular-nums}
.tier{display:inline-block;width:22px;height:22px;line-height:22px;text-align:center;border-radius:6px;color:#fff;font-weight:700;font-size:12px}
.tA{background:var(--a)}.tB{background:var(--b)}.tC{background:var(--c)}
.bar{height:6px;background:#eef0f3;border-radius:3px;width:90px;margin-top:4px}.bar i{display:block;height:6px;border-radius:3px;background:var(--acc)}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:20px 22px;margin:14px 0}
.card h3{margin:0;font-size:17px}.card .top{display:flex;justify-content:space-between;gap:12px;align-items:flex-start}
.card a{color:var(--acc);text-decoration:none}.card a:hover{text-decoration:underline}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:18px;margin-top:14px}
.f{margin:0 0 10px}.f label{display:block;font-size:11px;text-transform:uppercase;letter-spacing:.05em;color:var(--muted)}
.pill{display:inline-block;font-size:10px;font-weight:600;padding:1px 7px;border-radius:10px;margin-left:6px;vertical-align:1px;border:1px solid}
.high{color:var(--hi);border-color:#b7e1cb}.medium{color:var(--md);border-color:#f0d9a8}.low{color:var(--lo);border-color:#f5c2a8}.missing{color:var(--c);border-color:var(--line)}
.cite{font-size:11px;color:var(--muted);margin-left:4px}
.box{background:#f7f8fa;border-radius:8px;padding:12px 14px;font-size:13px}.box p{margin:0 0 8px}.box p:last-child{margin:0}
.sig{border-left:3px solid var(--acc);padding:2px 0 2px 10px;margin:0 0 8px;font-size:13px}.sig small{color:var(--muted)}
.flag{color:var(--lo);font-size:12px;margin-top:8px}
.ver{font-size:12px;color:var(--hi);margin:-4px 0 10px}.ver q{color:var(--muted)}
details{margin-top:12px;border:1px solid var(--line);border-radius:8px;padding:10px 14px;background:#fff}
summary{cursor:pointer;font-weight:600}summary small{font-weight:400;color:var(--muted)}
.md{font-size:13px;margin-top:8px}.md h2{font-size:14px;margin:16px 0 6px}.md table{font-size:12px;margin:6px 0}
.md th,.md td{padding:6px 8px}.md ul{padding-left:18px}.src{font-size:11px;color:var(--muted);word-break:break-all}
.filters{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin:0 0 12px}
.filters span{min-width:58px;font-size:11px;text-transform:uppercase;letter-spacing:.05em;color:var(--muted);margin:0 4px 0 10px}
.filters span:first-child{margin-left:0}
.chip{border:1px solid var(--line);background:#fff;border-radius:14px;padding:4px 11px;font:inherit;font-size:12px;cursor:pointer;color:var(--ink)}
.chip.on{background:var(--ink);color:#fff;border-color:var(--ink)}
.tag{display:inline-block;font-size:11px;background:#eef2ff;color:#3046b8;border-radius:4px;padding:1px 6px;margin-right:4px}
.contacts{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin:4px 0 12px}
.person{border:1px solid var(--line);border-radius:8px;padding:10px 12px}
.person label{display:block;font-size:11px;text-transform:uppercase;letter-spacing:.05em;color:var(--muted)}
.person b{font-size:14px}.person div{font-size:12px;color:var(--muted)}
.empty{display:none;color:var(--muted);padding:16px}
.parts{font-size:12px;color:var(--muted);margin-top:10px;font-family:ui-monospace,Menlo,monospace}
footer{color:var(--muted);font-size:12px;margin-top:48px;border-top:1px solid var(--line);padding-top:16px}
@media (max-width:760px){.stats{grid-template-columns:repeat(2,1fr)}.grid,.contacts{grid-template-columns:1fr}}
"""

STEPS = [
    ("FindAll", "Build the TAM", "Natural-language ICP to matched companies, each match condition cited."),
    ("Task API", "Enrich + rank", "Seven fields per account with Basis confidence; low-confidence points discounted."),
    ("Search + Extract", "Verify", "Find and read the pages that name each account's current web provider."),
    ("Monitor", "Watch signals", "Daily event-stream monitor per top account, structured output."),
    ("Task API", "Brief", "Cited why-now, angle, likely objection and discovery questions."),
    ("Deep Research", "Pre-meeting read", "Long cited report on the top 3 accounts."),
]

LABELS = {"agent_product": "Agent product", "web_data_use_case": "Web data use case",
          "current_web_provider": "Current web provider", "latest_funding": "Latest funding",
          "ai_eng_hiring": "AI engineering hiring", "employee_count_estimate": "Employees"}


def _stage(a: dict) -> str:
    v = str(a["fields"].get("funding_stage") or "").strip()
    return v if v and v.lower() != "not found" else "Unknown"


def _industry(a: dict) -> str:
    return str(a["fields"].get("industry") or "other").strip().lower() or "other"


def _person(a: dict, prefix: str, label: str) -> str:
    f, b = a["fields"], a["basis"]
    name = str(f.get(f"{prefix}_name") or "Not Found")
    title = str(f.get(f"{prefix}_title") or "")
    url = str(f.get(f"{prefix}_profile_url") or "")
    conf = b.get(f"{prefix}_name", {}).get("confidence", "missing")
    if name.lower() == "not found":
        return f'<div class="person"><label>{e(label)}</label><b>Not found publicly</b><div>Use the other contact or a data provider.</div></div>'
    link = f' · <a href="{e(url)}">profile</a>' if url and url.lower() != "not found" else ""
    cites = b.get(f"{prefix}_name", {}).get("citations") or []
    src = f' <a class="cite" href="{e(cites[0]["url"])}">[source]</a>' if cites else ""
    return (f'<div class="person"><label>{e(label)}<span class="pill {e(conf)}">{e(conf)}</span></label>'
            f'<b>{e(name)}</b><div>{e(title)}{link}{src}</div></div>')


def _field(acct: dict, key: str) -> str:
    v = acct["fields"].get(key, "")
    b = acct["basis"].get(key, {})
    conf = b.get("confidence", "missing")
    cites = b.get("citations") or []
    links = " ".join(f'<a class="cite" href="{e(c["url"])}" title="{e(" ".join(c.get("excerpts") or [])[:300])}">[{i}]</a>'
                     for i, c in enumerate(cites[:3], 1))
    return (f'<div class="f"><label>{e(LABELS.get(key, key))}<span class="pill {e(conf)}">{e(conf)}</span></label>'
            f'{e(str(v))}{links}</div>')


JS = """
const sel = {industry: "*", stage: "*"};
document.querySelectorAll(".chip").forEach(b => b.addEventListener("click", () => {
  sel[b.dataset.f] = b.dataset.v;
  document.querySelectorAll(`.chip[data-f="${b.dataset.f}"]`).forEach(x => x.classList.toggle("on", x === b));
  let shown = 0;
  document.querySelectorAll("tr[data-industry], .card[data-industry]").forEach(el => {
    const ok = ["industry", "stage"].every(k => sel[k] === "*" || el.dataset[k] === sel[k]);
    el.style.display = ok ? "" : "none";
    if (ok && el.tagName === "TR") shown++;
  });
  document.getElementById("empty").style.display = shown ? "none" : "block";
}));
"""


def _clip(t: str, n: int) -> str:
    return t if len(t) <= n else t[:n].rsplit(" ", 1)[0] + "…"


def _verified(a: dict) -> str:
    pc = a.get("provider_check")
    if not pc:
        return ""
    ev = pc.get("evidence") or []
    if not ev:
        return f'<div class="ver" style="color:var(--muted)">Search + Extract read {len(pc.get("urls_read") or [])} pages: no provider named.</div>'
    f = ev[0]
    return (f'<div class="ver">✓ Verified by Search + Extract ({len(pc.get("urls_read") or [])} pages read): '
            f'<q>{e(_clip(f["quote"], 150))}</q> <a class="cite" href="{e(f["url"])}">source</a></div>')


def _deep(a: dict) -> str:
    dr = a.get("deep_research")
    if not dr:
        return ""
    import markdown as md
    body = md.markdown(dr["markdown"], extensions=["tables"])
    srcs = " · ".join(f'<a href="{e(u)}">[{i}]</a>' for i, u in enumerate(dr["sources"], 1))
    return (f'<details><summary>Deep Research report <small>· Task API {e(dr["processor"])} processor · '
            f'{len(dr["sources"])} sources</small></summary><div class="md">{body}</div><div class="src">Sources: {srcs}</div></details>')


def _card(i: int, a: dict) -> str:
    left = "".join(_field(a, k) + (_verified(a) if k == "current_web_provider" else "")
                   for k in ["agent_product", "web_data_use_case", "current_web_provider", "latest_funding"])
    right_fields = "".join(_field(a, k) for k in ["ai_eng_hiring", "employee_count_estimate"])
    contacts = f'<div class="contacts">{_person(a, "technical_buyer", "Technical buyer")}{_person(a, "backup_contact", "Backup contact")}</div>'
    sigs = "".join(f'<div class="sig"><b>{e(s.get("signal_type", ""))}</b> · {e(s.get("summary", ""))}<br><small>{e(s.get("why_it_matters", ""))}</small></div>'
                   for s in (a.get("signals") or [])) or '<div class="sig"><small>No new signals yet.</small></div>'
    br = a.get("brief")
    brief = ""
    if br:
        qs = "".join(f"<li>{e(q.strip())}</li>" for q in str(br.get("discovery_questions", "")).split("|") if q.strip())
        brief = (f'<div class="box"><p><b>Why now.</b> {e(br.get("why_now", ""))}</p>'
                 f'<p><b>Parallel angle.</b> {e(br.get("parallel_angle", ""))}</p>'
                 f'<p><b>Likely objection.</b> {e(br.get("likely_objection", ""))}</p>'
                 f'<p><b>Discovery questions</b></p><ol style="margin:0;padding-left:18px">{qs}</ol></div>')
    ep = a.get("evalplan")
    if ep:
        from .evalplan import slug
        top3 = ", ".join(f"{r['criterion'].replace('_', ' ')} {r['weight']}%" for r in ep.get("decision_criteria", [])[:3])
        brief += (f'<div class="box" style="margin-top:10px"><p><b>Eval plan.</b> {e(ep.get("eval_question", ""))}</p>'
                  f'<p>Top criteria: {e(top3)} · {len(ep.get("gold_questions", []))} draft gold questions · '
                  f'<a href="evalplans/{e(slug(a["name"]))}/eval_plan.md">open plan</a></p></div>')
    short = {"web_data_use_case": "use case", "current_web_provider": "provider", "latest_funding": "funding",
             "ai_eng_hiring": "hiring", "agent_product": "product"}
    parts = " · ".join(f"{short.get(k, k)} {p['points']:g}/{p['max']}" for k, p in a["score_parts"].items())
    flags = "".join(f'<div class="flag">⚠ {e(f)}</div>' for f in a.get("flags", []))
    return f"""<div class="card" data-industry="{e(_industry(a))}" data-stage="{e(_stage(a))}"><div class="top"><div><h3>{i}. {e(a['name'])}</h3>
<span class="tag">{e(_industry(a).replace('_', ' '))}</span><span class="tag">{e(_stage(a))}</span>
<a href="{e(a['url'])}">{e(a['url'])}</a></div><div><span class="tier t{a['tier']}">{a['tier']}</span>
<b style="margin-left:8px;font-size:18px">{a['score']:g}</b></div></div>
<div class="grid"><div>{left}</div><div>{right_fields}<label style="font-size:11px;text-transform:uppercase;letter-spacing:.05em;color:var(--muted)">Signals (Monitor)</label>{sigs}</div></div>
{contacts}{brief}{_deep(a)}<div class="parts">score: {e(parts)} · signals +{a.get('signal_bonus', 0)}</div>{flags}</div>"""


def render(demo: bool = False) -> str:
    state, cfg = config.load_state(), config.icp()
    accts = state.get("accounts") or []
    tiers = {t: sum(1 for a in accts if a.get("tier") == t) for t in "ABC"}
    n_sig = sum(len(a.get("signals") or []) for a in accts)
    n_flag = sum(len(a.get("flags") or []) for a in accts)
    rows = "".join(
        f'<tr data-industry="{e(_industry(a))}" data-stage="{e(_stage(a))}"><td class="n">{i}</td><td><b>{e(a["name"])}</b><br><span style="color:var(--muted);font-size:12px">{e(str(a["fields"].get("agent_product", ""))[:90])}</span></td>'
        f'<td><span class="tier t{a["tier"]}">{a["tier"]}</span></td>'
        f'<td class="n">{a["score"]:g}<div class="bar"><i style="width:{min(a["score"], 100)}%"></i></div></td>'
        f'<td>{e(_industry(a).replace("_", " "))}</td><td style="white-space:nowrap">{e(_stage(a))}</td>'
        f'<td>{e(str(a["fields"].get("web_data_use_case", "")))}</td><td>{e(str(a["fields"].get("current_web_provider", "")))}</td>'
        f'<td>{e(str(a["fields"].get("technical_buyer_name", "")))}</td><td class="n">{len(a.get("signals") or [])}</td></tr>'
        for i, a in enumerate(accts, 1))
    top_n = cfg["briefs"]["top_n"]
    inds = sorted({_industry(a) for a in accts})
    stgs = sorted({_stage(a) for a in accts})
    chips = ('<div class="filters"><span>Industry</span><button class="chip on" data-f="industry" data-v="*">All</button>'
             + "".join(f'<button class="chip" data-f="industry" data-v="{e(v)}">{e(v.replace("_", " "))}</button>' for v in inds)
             + '</div><div class="filters"><span>Stage</span><button class="chip on" data-f="stage" data-v="*">All</button>'
             + "".join(f'<button class="chip" data-f="stage" data-v="{e(v)}">{e(v)}</button>' for v in stgs) + "</div>")
    tg = state.get("targeting") or {}
    tgt = (f"industries: {', '.join(tg.get('industries') or []) or 'any'} · stages: any")
    cards = "".join(_card(i, a) for i, a in enumerate(accts[:top_n], 1))
    steps = "".join(f'<div class="step"><small>{e(api)}</small><div>{e(t)}</div><p>{e(d)}</p></div>' for api, t, d in STEPS)
    banner = ('<div class="demo"><b>Demo data.</b> Every company and URL on this page is fictional (reserved '
              '<code>.example</code> domain). Run without <code>--demo</code> and a Parallel API key for real accounts.</div>') if demo else ""
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>AI-native prospecting on Parallel</title><style>{CSS}</style></head><body><div class="wrap">{banner}
<h1>AI-native prospecting, built on Parallel</h1>
<p class="sub">Every account below was found, enriched, verified, watched and researched with Parallel's APIs: FindAll, Task, Search, Extract, Monitor and Deep Research. Every claim links to its source.</p>
<div class="meta">findall {e(', '.join(state.get('findall_ids') or [state.get('findall_id', '-')]))} · generator {e(cfg['findall']['generator'])} · enrichment {e(cfg['enrichment']['processor'])} · {e(tgt)} · {date.today().isoformat()}</div>
<div class="stats"><div class="stat"><b>{len(accts)}</b><span>matched accounts</span></div>
<div class="stat"><b>{tiers['A']}</b><span>Tier A</span></div><div class="stat"><b>{tiers['B']}</b><span>Tier B</span></div>
<div class="stat"><b>{n_sig}</b><span>buying signals</span></div><div class="stat"><b>{n_flag}</b><span>low-confidence flags</span></div></div>
<h2>How it works</h2><div class="pipe">{steps}</div>
<h2>Ranked accounts</h2>{chips}<div style="overflow-x:auto"><table><thead><tr><th>#</th><th>Account</th><th>Tier</th><th>Score</th><th>Industry</th><th>Stage</th><th>Use case</th><th>Current provider</th><th>Buyer</th><th>Signals</th></tr></thead><tbody>{rows}</tbody></table><div class="empty" id="empty">No accounts match these filters.</div></div>
<h2>Top {top_n}: account briefs</h2>{cards}
<footer>Scoring weights live in config/icp.yaml. Confidence factors: high 1.0, medium 0.7, low 0.4. Built with the parallel-web Python SDK.</footer>
</div><script>{JS}</script></body></html>"""


def write(demo: bool = False) -> str:
    config.OUT_DIR.mkdir(parents=True, exist_ok=True)
    p = config.OUT_DIR / "report.html"
    p.write_text(render(demo), encoding="utf-8")
    return str(p)
