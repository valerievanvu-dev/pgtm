"""Upload, evaluate and train the account-fit decision model on Trajectory.

Run from the folder `pgtm fit export` wrote. Needs `pip install trajectory-sdk`, TRAJECTORY_API_KEY
and TRAJECTORY_AGENT_ID (the project, `agt_...`). These calls bill your Trajectory account, never
Parallel or Exa: the sandbox has no network and the harness calls no search API.

  python trajectory_fit.py upload [--smoke]        push the spec (--smoke: 2 train + 2 test tasks)
  python trajectory_fit.py options --model SLUG    algorithms, bounds and defaults for a model
  python trajectory_fit.py baseline --model SLUG   score the untrained model on the test split
  python trajectory_fit.py train --model SLUG [--steps N]
  python trajectory_fit.py eval --model SLUG --checkpoint ID   score a checkpoint on the test split

The spec ID is saved in .bench_id after upload, so later commands find it.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from trajectory import BenchmarkSpec, Client, TaskSpec
from trajectory.lib import DockerfileBuild, push
from trajectory.lib.platform_links import PlatformLinks

HERE = Path(__file__).resolve().parent
DEFAULT_MODEL = "nvidia/NVIDIA-Nemotron-3.5-Lightning-30B-A3B-BF16"  # cheapest trainable model on the price list


def _tasks(smoke: bool) -> list[dict]:
    rows = [json.loads(line) for line in (HERE / "tasks.jsonl").read_text(encoding="utf-8").splitlines() if line]
    if smoke:
        rows = [r for r in rows if r["split"] == "train"][:2] + [r for r in rows if r["split"] == "test"][:2]
    return rows


def _bench_id() -> str:
    p = HERE / ".bench_id"
    if not p.exists():
        raise SystemExit("No .bench_id here. Run `python trajectory_fit.py upload` first.")
    return p.read_text().strip()


def _link(client: Client, kind: str, *ids: str) -> str:
    """Platform URL for a spec or run. Costs one API call; a failure never fails the command."""
    try:
        return getattr(PlatformLinks.from_client(client), kind)(*ids)
    except Exception as e:  # noqa: BLE001
        return f"(no link: {type(e).__name__})"


def upload(client: Client, smoke: bool) -> None:
    meta = json.loads((HERE / "spec_meta.json").read_text(encoding="utf-8"))
    tasks = [
        TaskSpec(
            name=r["id"], split=r["split"], run_command="python /app/harness.py",
            env_vars={"FIT_INPUT": r["input"], "FIT_INSTRUCTIONS": meta["instructions"],
                      "FIT_LABEL": json.dumps(r["label"])},
            tags=[f"label:{r['label_tier']}", f"source:{r['label_source']}"],
        )
        for r in _tasks(smoke)
    ]
    spec = BenchmarkSpec(
        name=meta["spec_name"] + (" smoke" if smoke else ""),
        description=f"Account tier A/B/C from cached research, as of {meta['as_of']}. Labels: rule tier "
                    f"(soft, {meta['rule_weight']}) or human correction (hard).",
        benchmark_type="decision",
        runtime=DockerfileBuild("Dockerfile"),
        tasks=tasks,
    )
    agent_id = os.environ.get("TRAJECTORY_AGENT_ID") or None
    if not agent_id:
        raise SystemExit("Set TRAJECTORY_AGENT_ID to your project ID (agt_...).")
    uploaded = push(client, spec, agent_id=agent_id, root=HERE / "spec", build_images=True)
    (HERE / ".bench_id").write_text(uploaded.bench_id)
    ready = client.specs.retrieve_readiness(uploaded.bench_id)
    print(f"Spec {uploaded.bench_id}: {len(tasks)} tasks, ready={ready.ready}")
    print(_link(client, "spec", agent_id, uploaded.bench_id))


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("action", choices=["upload", "options", "baseline", "train", "eval"])
    p.add_argument("--model", default=DEFAULT_MODEL)
    p.add_argument("--smoke", action="store_true", help="upload: 4 tasks only, to check the harness first")
    p.add_argument("--steps", type=int, default=20, help="train: optimizer steps (start small; watch the cost)")
    p.add_argument("--batch-size", type=int, default=32)
    p.add_argument("--lr", type=float, default=1e-5, help="train: learning rate (Trajectory default 1e-4 swung between answers)")
    p.add_argument("--checkpoint", help="eval: checkpoint ID from the training run")
    a = p.parse_args()
    client = Client()

    if a.action == "upload":
        upload(client, a.smoke)
    elif a.action == "options":
        print(client.rl.list_options(bench_id=_bench_id(), base_model_slug=a.model))
    elif a.action in ("baseline", "eval"):
        if a.action == "eval" and not a.checkpoint:
            raise SystemExit("eval needs --checkpoint")
        kw = {"parent_checkpoint_id": a.checkpoint} if a.checkpoint else {}
        run = client.evals.create(bench_id=_bench_id(), base_model_slug=a.model,
                                  display_name="Baseline" if a.action == "baseline" else f"Checkpoint {a.checkpoint}",
                                  **kw)
        print("Evaluation:", run.eval_run_id, _link(client, "evaluation", run.eval_run_id))
    elif a.action == "train":
        run = client.rl.train(
            bench_id=_bench_id(), base_model_slug=a.model,
            options={"algorithm": "rlcd", "num_steps": a.steps, "batch_size": a.batch_size, "learning_rate": a.lr, "group_size": 1,
                     "min_trajectories_per_group": 1, "train_on_all_fail": True, "train_on_all_pass": True,
                     "train_on_zero_advantage": True},
        )
        print("Training:", run.training_run_id, _link(client, "training", run.training_run_id))


if __name__ == "__main__":
    main()
