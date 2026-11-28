"""Runs inside Trajectory's sandbox, once per task: one account-fit decision.

Inputs (task env vars): FIT_INPUT (the account profile), FIT_INSTRUCTIONS (what fit means),
FIT_LABEL (JSON list of probabilities for tiers A, B, C, shown to the model as strong, possible, poor fit). The label is never sent to the model.

Rewards:
- decision.outcome.0..2 (weight 0): the label vector that RLCD trains against with Brier loss.
- accuracy (weight 1): chosen tier equals the label's top tier. This is the reported score.
- brier (weight 0): 1 minus the Brier loss, for comparing calibration between runs.
"""
import json
import os

from trajectory import Client

CHOICES = ["strong fit", "possible fit", "poor fit"]  # tiers A, B, C

client = Client()
tid = client.trajectories.create().tid
label = json.loads(os.environ["FIT_LABEL"])
if len(label) != len(CHOICES) or abs(sum(label) - 1) > 1e-6:
    raise ValueError("FIT_LABEL must be 3 probabilities summing to 1")
expected = CHOICES[max(range(len(CHOICES)), key=lambda i: label[i])]

response = client.decisions.create(
    model="policy",
    input=os.environ["FIT_INPUT"],
    questions=[{
        "type": "choice",
        "name": "tier",
        "instructions": os.environ["FIT_INSTRUCTIONS"],
        "choices": [{"value": c} for c in CHOICES],
    }],
    x_trajectory_id=tid,
    idempotency_key=f"{tid}:tier",
)
if response.result is None:
    raise RuntimeError("Decision did not return a result")

for i, y in enumerate(label):
    client.trajectories.log_reward(
        tid, name=f"decision.outcome.{i}", value=float(y), min_value=0, max_value=1, weight=0,
        extra_body={"reward_id": f"{tid}:outcome:{i}"},
    )

probs = {p.value: p.probability for p in response.result.probabilities}
brier = 0.5 * sum((probs.get(c, 0.0) - y) ** 2 for c, y in zip(CHOICES, label))
client.trajectories.log_reward(
    tid, name="accuracy", value=float(response.result.choice == expected), weight=1,
    explanation=f"chose {response.result.choice}, label {expected}",
    extra_body={"reward_id": f"{tid}:accuracy"},
)
client.trajectories.log_reward(
    tid, name="brier", value=1 - brier, weight=0, explanation="1 - Brier loss; higher is better calibrated",
    extra_body={"reward_id": f"{tid}:brier"},
)
client.trajectories.complete(tid, termination_reason="ENV_DONE")
