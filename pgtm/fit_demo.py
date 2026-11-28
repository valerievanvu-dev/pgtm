"""Live demo of the deployed account-fit model: pick an account, ask the model, see its answer.

`pgtm --workspace finserv fit demo` serves http://127.0.0.1:8766. Each click is one live call to
the model on Trajectory (the project's production slug), using your `trajectory login` credential
or TRAJECTORY_API_KEY. It reads the files `pgtm fit export` wrote; nothing calls Parallel or Exa.
"""
from __future__ import annotations

import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import config, fit

CHOICE_NAMES = ["strong fit", "possible fit", "poor fit"]  # tiers A, B, C, as the model was trained
HERE = Path(__file__).resolve().parent


def _accounts(export_dir: Path) -> tuple[list[dict], str]:
    meta = json.loads((export_dir / "spec_meta.json").read_text(encoding="utf-8"))
    labels = fit.read_labels()
    by_name = {r["name"]: r for r in labels.values()}
    out = []
    for line in (export_dir / "tasks.jsonl").read_text(encoding="utf-8").splitlines():
        if not line:
            continue
        t = json.loads(line)
        name = t["input"].split("\n")[1].removeprefix("Company: ")
        row = by_name.get(name, {})
        human = str(row.get("label", "")).strip().upper()
        out.append({
            "id": t["id"], "name": name, "split": t["split"], "input": t["input"],
            "rule": CHOICE_NAMES["ABC".index(row["rule_tier"])] if row.get("rule_tier") in ("A", "B", "C") else "",
            "yours": CHOICE_NAMES["ABC".index(human)] if human in ("A", "B", "C") else "",
        })
    out.sort(key=lambda a: (a["split"] != "test", a["name"].lower()))
    return out, meta["instructions"]


def serve(port: int = 8766, model: str = "pgtm-account-fit") -> None:
    try:
        from trajectory import Client
    except ImportError:
        raise SystemExit("Install the Trajectory SDK first: pip install -e '.[trajectory]'")
    export_dir = config.OUT_DIR / "trajectory" / "fit"
    if not (export_dir / "tasks.jsonl").exists():
        raise SystemExit(f"No export in {export_dir}. Run `pgtm fit export` first.")
    accounts, instructions = _accounts(export_dir)
    by_id = {a["id"]: a for a in accounts}
    client = Client()
    page = (HERE / "fit_demo.html").read_text(encoding="utf-8")
    page = page.replace("__ACCOUNTS__", json.dumps(
        [{k: a[k] for k in ("id", "name", "split", "rule", "yours", "input")} for a in accounts]))
    page = page.replace("__MODEL__", json.dumps(model))

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # quiet
            pass

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path in ("/", "/index.html"):
                self._send(200, page.encode(), "text/html; charset=utf-8")
            else:
                self._send(404, b"not found", "text/plain")

        def do_POST(self):
            if self.path != "/api/decide":
                return self._send(404, b"not found", "text/plain")
            n = int(self.headers.get("Content-Length") or 0)
            acct = by_id.get(json.loads(self.rfile.read(n) or b"{}").get("id"))
            if not acct:
                return self._send(400, b'{"error":"unknown account"}', "application/json")
            tid = None
            try:
                tid = client.trajectories.create().tid
                t0 = time.monotonic()
                r = client.decisions.create(
                    model=model, input=acct["input"], x_trajectory_id=tid, idempotency_key=f"{tid}:tier",
                    questions=[{"type": "choice", "name": "tier", "instructions": instructions,
                                "choices": [{"value": v} for v in CHOICE_NAMES]}],
                )
                ms = round((time.monotonic() - t0) * 1000)
                client.trajectories.complete(tid, termination_reason="ENV_DONE")
                res = r.result
                body = {"choice": res.choice, "ms": ms, "trajectory_id": tid,
                        "probabilities": {p.value: p.probability for p in res.probabilities},
                        "tokens": res.usage.total_tokens if res.usage else None}
                self._send(200, json.dumps(body).encode(), "application/json")
            except Exception as e:  # noqa: BLE001
                if tid:
                    try:
                        client.trajectories.complete(tid, termination_reason="ERROR")
                    except Exception:  # noqa: BLE001
                        pass
                self._send(502, json.dumps({"error": f"{type(e).__name__}: {str(e)[:300]}"}).encode(),
                           "application/json")

    print(f"Account-fit demo: http://127.0.0.1:{port}  (model {model}; Ctrl+C to stop)")
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
