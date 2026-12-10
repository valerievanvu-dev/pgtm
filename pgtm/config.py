"""Load YAML config and manage the on-disk run state."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"
OUT_DIR = ROOT / "out"            # live results
STATE_FILE = OUT_DIR / "state.json"
DEMO = False
ICP_FILE = "icp.yaml"
WORKSPACE = ""


def use_workspace(name: str | None) -> None:
    """A named workspace (e.g. `--workspace fintech`) reads config/icp.<name>.yaml and writes to out/<name>/,
    so a fresh demo never mixes with earlier runs."""
    global OUT_DIR, STATE_FILE, ICP_FILE, WORKSPACE
    if not name:
        return
    WORKSPACE = name
    if (CONFIG_DIR / f"icp.{name}.yaml").exists():
        ICP_FILE = f"icp.{name}.yaml"
    OUT_DIR = OUT_DIR / name
    STATE_FILE = OUT_DIR / "state.json"


def use_demo(demo: bool) -> None:
    """Demo output goes to out/demo/ so it can never mix with live results."""
    global OUT_DIR, STATE_FILE, DEMO
    DEMO = demo
    OUT_DIR = ROOT / "out" / "demo" if demo else ROOT / "out"
    if WORKSPACE:
        OUT_DIR = OUT_DIR / WORKSPACE
    STATE_FILE = OUT_DIR / "state.json"


def load_yaml(name: str) -> dict[str, Any]:
    with open(CONFIG_DIR / name, encoding="utf-8") as f:
        return yaml.safe_load(f)


def icp() -> dict[str, Any]:
    return load_yaml(ICP_FILE)


def pricing() -> dict[str, Any]:
    return load_yaml("pricing.yaml")


def load_state() -> dict[str, Any]:
    if not STATE_FILE.exists():
        return {}
    state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    if not DEMO and str(state.get("findall_id", "")).startswith("findall_demo_"):
        # Left over from a demo run in an older version: never send demo IDs to the live API.
        STATE_FILE.rename(STATE_FILE.with_name("state.demo-leftover.json"))
        print("Found demo data in out/state.json; moved it aside and starting fresh with live data.")
        return {}
    return state


def save_state(state: dict[str, Any]) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, indent=2, default=str), encoding="utf-8")


def match_conditions(cfg: dict[str, Any], industries: list[str] | None = None) -> list[dict[str, str]]:
    """Base conditions plus the industry condition built from `targeting`. No stage filter: any stage."""
    tg = cfg.get("targeting", {})
    industries = tg.get("industries", []) if industries is None else industries
    out = [{"name": m["name"], "description": m["description"].strip()} for m in cfg["findall"]["match_conditions"]]
    if industries:
        opts = tg["industry_options"]
        bad = [i for i in industries if i not in opts]
        if bad:
            raise SystemExit(f"Unknown industry {bad}. Choose from: {', '.join(opts)}")
        out.append({"name": "industry_check",
                    "description": "A large share of the company's customers are in: "
                                   + "; ".join(" ".join(opts[i].split()) for i in industries)
                                   + ", or it sells a product made for that industry."})
    return out


# Sites that list companies but are not the company's own website.
AGGREGATOR_DOMAINS = {
    "crunchbase.com", "linkedin.com", "pitchbook.com", "tracxn.com", "cbinsights.com", "wikipedia.org",
    "craft.co", "zoominfo.com", "owler.com", "dealroom.co", "golden.com", "builtin.com", "wellfound.com",
    "angel.co", "ycombinator.com", "producthunt.com", "g2.com", "capterra.com", "glassdoor.com",
    "indeed.com", "bloomberg.com", "techcrunch.com", "forbes.com", "businesswire.com", "prnewswire.com",
    "github.com", "x.com", "twitter.com", "facebook.com", "medium.com", "substack.com", "apps.apple.com",
    "play.google.com", "rocketreach.co", "apollo.io", "signalhire.com", "f6s.com", "eu-startups.com",
}


def domain(url: str) -> str:
    """Bare registrable-ish host of a URL: 'https://www.Foo.ai/about' -> 'foo.ai'."""
    from urllib.parse import urlparse
    u = str(url or "").strip()
    if not u or u.lower() in ("not found", "unknown", "n/a", "none"):
        return ""
    host = urlparse(u if "://" in u else "https://" + u).hostname or ""
    host = host.lower()
    return host[4:] if host.startswith("www.") else host


def is_aggregator(url: str) -> bool:
    d = domain(url)
    return any(d == a or d.endswith("." + a) for a in AGGREGATOR_DOMAINS)


def homepage(url: str) -> str:
    """Official homepage for a company URL, or '' if it is missing or an aggregator page."""
    from urllib.parse import urlparse
    d = domain(url)
    if not d or "." not in d or is_aggregator(url):
        return ""
    host = urlparse(url if "://" in url else "https://" + url).hostname.lower()
    return f"https://{host}"


def excluded(name: str, url: str, cfg: dict[str, Any]) -> str | None:
    """Name of the exclude_list entry this account matches, if any."""
    d, n = domain(url), _norm(name)
    for ex in (cfg["findall"].get("exclude_list") or []) + (cfg.get("parallel_customers") or []):
        ed = domain(ex.get("url", ""))
        if (ed and d and (d == ed or d.endswith("." + ed))) or (_norm(ex["name"]) and _norm(ex["name"]) == n):
            return ex["name"]
    return None


def _norm(name: str) -> str:
    """Company name without punctuation and legal suffixes, for matching."""
    import re
    s = re.sub(r"[^a-z0-9 ]", " ", str(name or "").lower())
    s = re.sub(r"\b(inc|llc|ltd|pbc|corp|corporation|co|company|technologies|labs|ai)\b", " ", s)
    return " ".join(s.split())


def all_industries(cfg: dict[str, Any]) -> list[str]:
    return list(cfg.get("targeting", {}).get("industry_options", {}))


def seed_accounts(cfg: dict[str, Any], industries: list[str] | None) -> list[dict[str, str]]:
    """Named accounts to research for the targeted industries (all of them if none are targeted)."""
    seeds = cfg.get("targeting", {}).get("seed_accounts") or {}
    keys = industries or list(seeds)
    return [{**s, "industry": k} for k in keys for s in (seeds.get(k) or [])]


def enrichment_fields(cfg: dict[str, Any]) -> dict[str, dict[str, str]]:
    """Enrichment fields from YAML plus the generated `industry` and `funding_stage` fields."""
    keys = list(cfg.get("targeting", {}).get("industry_options", {}))
    fields = dict(cfg["enrichment"]["fields"])
    fields["industry"] = {"description": "Primary industry the company sells into. Return exactly one of: "
                                         + ", ".join(keys + ["other"]) + "."}
    fields["funding_stage"] = {"description": "Stage of the most recent priced round, e.g. Seed, Series A, Series B, "
                                              "Series C, Series D+, or 'Not Found'."}
    return fields


def enrichment_json_schema(fields: dict[str, dict[str, str]]) -> dict[str, Any]:
    """Turn the YAML field list into the JSON Schema the Task API expects."""
    return {
        "type": "object",
        "properties": {k: {"type": "string", "description": v["description"].strip()} for k, v in fields.items()},
        "required": list(fields),
        "additionalProperties": False,
    }
