"""Unit tests for the account-fit export: labels, splits and what the model is allowed to see."""
from datetime import date

from pgtm import fit

CFG_SCORING = {
    "confidence_factor": {"high": 1.0, "medium": 0.7, "low": 0.4, "missing": 0.6},
    "points": {"web_data_use_case": 25, "current_web_provider": 20, "latest_funding": 15,
               "ai_eng_hiring": 10, "agent_product": 15},
    "funding_window_months": 12, "core_use_cases": ["deep_research"], "competitors": ["exa"],
    "signal_bonus_per_event": 5, "signal_bonus_cap": 15, "tiers": {"A": 70, "B": 50},
}
CFG = {"scoring": CFG_SCORING, "findall": {"objective": "AI fintechs"}}
AS_OF = date(2026, 11, 28)


def _acct(name, url, **fields):
    hi = {"confidence": "high", "citations": []}
    return {"name": name, "url": url, "description": "", "fields": fields, "basis": {k: hi for k in fields}}


STRONG = _acct("Strong Co", "https://strong.example", web_data_use_case="deep_research",
               current_web_provider="Exa", latest_funding="Series B | 2026-06", ai_eng_hiring="3 roles",
               agent_product="agents", technical_buyer_name="Jane Doe",
               technical_buyer_profile_url="https://strong.example/team/jane")
WEAK = _acct("Weak Co", "https://weak.example", web_data_use_case="other", latest_funding="Not Found")


def test_labels_sum_to_one_and_top_is_the_tier():
    for t in fit.CHOICES:
        for vec in (fit.soft_label(t, 0.8), fit.hard_label(t)):
            assert abs(sum(vec) - 1) < 1e-9
            assert fit.CHOICES[vec.index(max(vec))] == t
    assert fit.soft_label("B", 0.8) == [0.1, 0.8, 0.1]


def test_profile_hides_contacts_score_and_tier():
    text = fit.profile({**STRONG, "score": 99, "tier": "A"}, AS_OF)
    assert "Jane Doe" not in text and "team/jane" not in text
    assert "score" not in text.lower() and "tier" not in text.lower()
    assert "2026-11-28" in text and "current_web_provider: Exa | high" in text


def test_rule_label_is_soft_and_human_label_wins():
    ex = fit.build_examples([STRONG, WEAK], {}, CFG, AS_OF)
    by = {e["id"]: e for e in ex}
    assert by["fit-strong-example"]["label_tier"] == "A" and by["fit-strong-example"]["label_source"] == "rule"
    assert by["fit-weak-example"]["label_tier"] == "C"
    human = fit.build_examples([STRONG], {"strong.example": {"label": "b"}}, CFG, AS_OF)[0]
    assert human["label"] == [0.0, 1.0, 0.0] and human["label_source"] == "human"


def test_skip_drops_and_bad_label_stops():
    assert fit.build_examples([STRONG], {"strong.example": {"label": "SKIP"}}, CFG, AS_OF) == []
    try:
        fit.build_examples([STRONG], {"strong.example": {"label": "maybe"}}, CFG, AS_OF)
    except SystemExit:
        return
    raise AssertionError("expected SystemExit")


def test_split_is_stable_and_both_splits_exist():
    assert fit.split_for("strong.example", 0.2) == fit.split_for("strong.example", 0.2)
    accts = [_acct(f"Co {i}", f"https://co{i}.example", agent_product="x") for i in range(3)]
    for share in (0.0, 1.0):  # force everything to one side; the export must still produce both splits
        splits = {e["split"] for e in fit.build_examples(accts, {}, CFG, AS_OF, test_share=share)}
        assert splits == {"train", "test"}


def test_profile_links_and_buyer_evidence_are_removed():
    a = _acct("Co", "https://co.example", technical_buyer_title="CTO", ai_initiative="agents")
    a["basis"]["technical_buyer_title"] = {"confidence": "high", "citations": [{"excerpts": ["Jane Roe CTO"]}]}
    a["basis"]["ai_initiative"] = {"confidence": "high", "citations": [
        {"excerpts": ["Launched agents, says [Jo Bloggs](https://www.linkedin.com/in/jo-bloggs-123) today"]}]}
    text = fit.profile(a, AS_OF)
    assert "Jane Roe" not in text and "linkedin.com/in" not in text
    assert "technical_buyer_title: CTO | high" in text and "Launched agents" in text


def test_fit_ignores_funding_and_rewards_adoption():
    bank = _acct("Big Bank", "https://bank.example", ai_initiative="Launched an LLM research agent, 2026-03",
                 agent_product="advisor assistant", web_data_use_case="deep_research",
                 current_web_provider="In-house crawler", ai_eng_hiring="20 roles", latest_funding="Not Found")
    funded = {**bank, "fields": {**bank["fields"], "latest_funding": "Series B | 2026-10"}}
    assert fit.prior(bank, CFG)["tier"] == "A"
    assert fit.prior(bank, CFG)["score"] == fit.prior(funded, CFG)["score"]
    assert "latest_funding" not in fit.profile(funded, AS_OF)
