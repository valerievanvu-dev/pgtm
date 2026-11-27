"""Unit tests: rules that must hold exactly, with no API calls and no tolerance.

The eval gate (pgtm/gate.py) checks quality, which varies a little from run to run. These tests
check logic, which must never vary: if one fails, the code is wrong, not unlucky.
"""
import json
from datetime import date

from pgtm import config, evalplan, score, verify
from pgtm.scorecard import run as sc


# ---------------------------------------------------------------- scorecard grading
def test_blank_gold_answers_are_skipped(tmp_path, monkeypatch):
    """A blank answer is contained in every string, so it would count as a hit. It must be dropped."""
    rows = [{"id": "a", "problem": "q1", "answer": ""}, {"id": "b", "problem": "q2", "answer": "Chicago"}]
    (tmp_path / "gold_search.jsonl").write_text("\n".join(json.dumps(r) for r in rows))
    monkeypatch.setattr(sc, "HERE", tmp_path)
    assert [r["id"] for r in sc._load("gold_search.jsonl")] == ["b"]


def test_gold_set_with_no_answers_stops(tmp_path, monkeypatch):
    (tmp_path / "gold_search.jsonl").write_text(json.dumps({"id": "a", "problem": "q", "answer": " "}))
    monkeypatch.setattr(sc, "HERE", tmp_path)
    try:
        sc._load("gold_search.jsonl")
    except SystemExit:
        return
    raise AssertionError("expected SystemExit")


def test_any_listed_answer_counts():
    assert sc._match("Tel Aviv, Israel", ["New York", "Tel Aviv"])
    assert not sc._match("London", ["New York", "Tel Aviv"])


def test_match_is_normalised_but_not_empty():
    assert sc._match("Chicago, IL", "chicago")
    assert not sc._match("", "chicago")
    assert not sc._match("Boston", "Chicago")


# ---------------------------------------------------------------- eval plan
def test_weights_rescale_to_100_and_cover_every_criterion():
    out = evalplan._weights([{"criterion": "Accuracy", "weight": 3, "why": ""},
                             {"criterion": "cost", "weight": 1, "why": ""},
                             {"criterion": "vibes", "weight": 50, "why": ""}])  # unknown: dropped
    assert sum(r["weight"] for r in out) == 100
    assert {r["criterion"] for r in out} == set(evalplan.CRITERIA)
    assert out[0]["criterion"] == "accuracy" and out[0]["weight"] == 75


def test_named_competitor_is_the_incumbent_even_with_in_house_parts():
    s = evalplan.setups({"fields": {"web_data_use_case": "search_grounding",
                                    "current_web_provider": "Exa + in-house docs index"}})
    assert s["baseline"].startswith("Incumbent")
    assert s["harness_competitors"] == ["exa"]
    assert s["track"] == "search"


def test_unknown_provider_asks_the_champion():
    s = evalplan.setups({"fields": {"web_data_use_case": "deep_research", "current_web_provider": "Not Found"}})
    assert "ask the champion" in s["baseline"]
    assert s["track"] is None  # the scorecard has no deep-research track: the plan must say so


# ---------------------------------------------------------------- scoring and verify
def _acct(conf: str) -> dict:
    f = {"web_data_use_case": "search_grounding", "current_web_provider": "Not Found", "latest_funding": "Not Found",
         "ai_eng_hiring": "Not Found", "agent_product": "Not Found", "technical_buyer_name": "Ada"}
    return {"name": "X", "fields": f, "basis": {"web_data_use_case": {"confidence": conf}}}


def test_low_confidence_claim_gets_40_percent_and_a_flag():
    s = config.icp()["scoring"]
    low = score.score_account(_acct("low"), s, date(2026, 11, 26))
    high = score.score_account(_acct("high"), s, date(2026, 11, 26))
    assert low["score_parts"]["web_data_use_case"]["points"] == round(0.4 * s["points"]["web_data_use_case"], 1)
    assert high["score_parts"]["web_data_use_case"]["points"] == s["points"]["web_data_use_case"]
    assert any("low confidence" in f for f in low["flags"])


def test_provider_quotes_match_whole_words_only():
    assert verify._quotes("see example.com for docs", ["exa"]) == []
    assert verify._quotes("we call Exa for web search", ["exa"])[0][0] == "exa"


# ---------------------------------------------------------------- harness kit
def _kit(tmp_path, answer="Chicago"):
    (tmp_path / "harness.yaml").write_text("name: t\nsetups: [parallel:fast, exa]\nresults_per_query: 5\nrepeats: 3\n")
    (tmp_path / "gold.jsonl").write_text(json.dumps({"id": "q1", "problem": "HQ?", "answer": answer}) + "\n")
    return tmp_path


def test_fingerprint_changes_when_answers_change(tmp_path):
    from pgtm import kit
    a = kit.fingerprint(_kit(tmp_path))["fingerprint"]
    b = kit.fingerprint(_kit(tmp_path, "Boston"))["fingerprint"]
    assert a != b


def test_run_refuses_after_settings_change(tmp_path):
    from pgtm import kit
    folder = _kit(tmp_path)
    kit.lock(folder)
    (folder / "harness.yaml").write_text("name: t\nsetups: [parallel:fast, exa]\nresults_per_query: 10\nrepeats: 3\n")
    try:
        kit._check_lock(folder)
    except SystemExit as ex:
        assert "harness.yaml changed" in str(ex)
        return
    raise AssertionError("expected SystemExit")


def test_head_to_head_counts_every_loss():
    from pgtm import kit
    pq = {"q1": {"parallel:fast": 1.0, "parallel:advanced": 1.0, "exa": 0.0},
          "q2": {"parallel:fast": 0.0, "parallel:advanced": 0.33, "exa": 1.0},
          "q3": {"parallel:fast": 1.0, "exa": 1.0}}
    h = kit.head_to_head(pq)
    assert [x["id"] for x in h["wins"]] == ["q1"]
    assert [x["id"] for x in h["losses"]] == ["q2"] and h["losses"][0]["other_setup"] == "exa"
    assert [x["id"] for x in h["ties"]] == ["q3"]


def test_lock_refuses_queries_that_contain_the_answer(tmp_path):
    import pytest
    import yaml
    from pgtm import kit
    (tmp_path / "gold.jsonl").write_text(json.dumps({"id": "q1", "problem": "Docket for X v. Y?", "answer": ["24-1068"],
                                                     "search_queries": ["X v Y 24-1068"]}) + "\n")
    (tmp_path / "harness.yaml").write_text(yaml.safe_dump({"name": "t", "setups": ["parallel:fast"]}))
    assert kit.leaks([json.loads((tmp_path / "gold.jsonl").read_text())]) == ["q1"]
    with pytest.raises(SystemExit, match="contain the answer"):
        kit.lock(tmp_path)
    (tmp_path / "harness.yaml").write_text(yaml.safe_dump({"name": "t", "setups": ["parallel:fast"], "queries": "question_only"}))
    assert kit.lock(tmp_path)["gold_rows_answered"] == 1


def test_search_answers_match_whole_words_only():
    assert not sc.found("7%", "In 2017 the program grew.")          # "7" inside "2017" is not a hit
    assert sc.found(["7%", "7 percent"], "grew by 7 percent a year")
    assert not sc.found(["7%", "7 percent"], "see 29 CFR 7 for details")  # bare number ignored when a worded form exists
    assert sc.found("24-1068", "Docket No. 24–1068 decided")         # punctuation still normalised
    assert sc.found(["500"], "at least 500 consumers")               # bare number used when it is the only answer


def test_percent_sign_matches_the_word_percent():
    assert sc.found(["7%", "7 percent"], "the average annual growth rate was 7%.")
    assert sc.found(["14 percent"], "acute dietary risk was 14% of the aPAD")


def test_rate_limits_are_retried_not_counted_as_misses(monkeypatch):
    monkeypatch.setattr(sc.time, "sleep", lambda s: None)
    calls = {"n": 0}

    class RateLimited(Exception):
        status_code = 429

    def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            raise RateLimited("429 Too Many Requests")
        return ["the answer is 24-1068"]

    texts, _ = sc._with_retry(object(), "exa", flaky)
    assert calls["n"] == 3 and sc.found("24-1068", texts[0])


def test_other_errors_are_not_retried(monkeypatch):
    import pytest
    monkeypatch.setattr(sc.time, "sleep", lambda s: None)
    with pytest.raises(ValueError):
        sc._with_retry(object(), "exa", lambda: (_ for _ in ()).throw(ValueError("bad request")))


def test_run_with_too_many_errors_is_invalid(tmp_path, monkeypatch):
    import pytest
    import yaml
    from pgtm import kit
    (tmp_path / "gold.jsonl").write_text(json.dumps({"id": "q1", "problem": "Q?", "answer": ["x"]}) + "\n")
    (tmp_path / "harness.yaml").write_text(yaml.safe_dump({"name": "t", "setups": ["parallel:fast"], "repeats": 1,
                                                          "results_per_query": 5, "queries": "question_only"}))
    kit.lock(tmp_path)
    monkeypatch.setattr(sc, "search", lambda *a, **k: [{"config": "parallel:fast", "accuracy": 0, "accuracy_sd": 0, "error_rate": 0.5,
                                                          "p50_s": 1, "p95_s": 1, "cost_per_1k": 1, "chars_p50": 0,
                                                          "cells": [{"id": "q1", "hit": False, "error": "429", "rep": 0, "chars": 0}]}])
    with pytest.raises(SystemExit, match="INVALID RUN"):
        kit.run(type("C", (), {"is_demo": False})(), tmp_path)
    assert "Invalid run" in (tmp_path / "report.html").read_text()


def test_ranges_and_gap_are_honest_about_small_samples():
    from pgtm import kit
    # 12 questions: A gets all, B misses one. Too close to call on 12.
    pq = {f"q{i}": {"parallel:basic": 1.0, "exa": 0.0 if i == 0 else 1.0} for i in range(12)}
    g = kit.gap(pq, "parallel:basic", "exa")
    assert round(g["diff"], 3) == round(1 / 12, 3) and g["lo"] == 0 and not g["clear"]
    lo, hi = kit.ranges(pq)["exa"]
    assert lo < 11 / 12 <= hi <= 1
    assert kit.ranges(pq) == kit.ranges(pq)  # fixed seed: same input, same ranges
    # A large, consistent gap is clear.
    wide = {f"q{i}": {"parallel:basic": 1.0, "exa": 0.0 if i % 2 else 1.0} for i in range(40)}
    assert kit.gap(wide, "parallel:basic", "exa")["clear"]


def test_cost_per_correct_answer():
    from pgtm import kit
    assert kit.cost_per_correct(16, 0.8) == 0.02          # $16 per 1K at 80% -> 2 cents per correct answer
    assert kit.cost_per_correct(None, 0.9) is None and kit.cost_per_correct(5, 0) is None
