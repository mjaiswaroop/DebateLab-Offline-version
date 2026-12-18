"""Unit tests for the Phase 2 First-Order Logic inference engine and offline evaluator."""

from app.services.logic_engine import (
    DEBATE_RULES,
    backward_chain,
    build_why_explanation,
    extract_speech_facts,
    forward_chain,
    get_missing_info_followup,
    match_topic_tfidf,
    recognize_intent,
    unify,
)
from app.services.gemini import _heuristic_chat_reply
from app.services.offline_evaluator import TOPIC_KNOWLEDGE_BASE, offline_evaluator


def test_unify_binds_variables_and_rejects_conflicts():
    assert unify(("wpm", "?s", "?w"), ("wpm", "speech1", 140)) == {"?s": "speech1", "?w": 140}
    assert unify(("wpm", "?s", "?s"), ("wpm", "a", "b")) is None
    assert unify(("pacing_ok", "s1"), ("pacing_ok", "s1")) == {}


def test_forward_and_backward_chaining_prove_competitive_speech():
    assert len(DEBATE_RULES) >= 15

    text = (
        "Artificial intelligence improves productivity because automated tooling removes repetitive tasks. "
        "Therefore, governments should fund retraining programs rather than banning innovation. "
        "Empirical data shows that countries investing in education see higher wage growth."
    )
    facts = extract_speech_facts(
        speech_id="s1",
        text=text,
        wpm=140,
        filler_count=1,
        hedging_count=0,
        premise_count=2,
        fallacy_count=0,
    )
    derived, trace = forward_chain(facts)

    assert ("pacing_ok", "s1") in derived
    assert ("delivery_strong", "s1") in derived
    assert ("case_persuasive", "s1") in derived
    assert ("round_competitive", "s1") in derived
    assert any(step.rule_name == "R18" for step in trace)

    proved, _, proof_lines = backward_chain(("round_competitive", "s1"), set(facts))
    assert proved is True
    assert any("PROVED" in line for line in proof_lines)

    explanation = build_why_explanation(trace, derived, speech_id="s1")
    assert "R18" in explanation
    assert "PROVED" in explanation


def test_backward_chaining_fails_and_triggers_followup_when_warrant_missing():
    facts = extract_speech_facts(
        speech_id="s2",
        text="AI is good for everyone and we should adopt it.",
        wpm=130,
        filler_count=0,
        hedging_count=0,
        premise_count=1,
        fallacy_count=0,
    )
    derived, _ = forward_chain(facts)

    assert ("needs_followup", "s2") in derived
    followup = get_missing_info_followup(derived, speech_id="s2")
    assert followup is not None

    proved, _, _ = backward_chain(("round_competitive", "s2"), derived)
    assert proved is False


def test_intent_recognition():
    assert recognize_intent("Why did you give me that score?") == "ask_why"
    assert recognize_intent("How do I fix the fallacy?") == "ask_fallacy"
    assert recognize_intent("Was my pacing and WPM okay?") == "ask_delivery"
    assert recognize_intent("Give me a counter rebuttal") == "ask_rebuttal"
    assert recognize_intent("What evidence should I add?") == "ask_evidence"
    assert recognize_intent("Hello") == "greeting"


def test_offline_evaluator_uses_logic_engine():
    res = offline_evaluator.evaluate(
        text="AI is better than everything and companies are adopting it fast.",
        topic="AI in education",
    )
    assert res.speech_detected is True
    assert len(res.coaching_tips) >= 1
    assert "Inference trace" in res.coaching_tips[0] or "Repair logical fallacy" in res.coaching_tips[0]


def test_tfidf_topic_matching_and_multiturn_chat_memory():
    topic_docs = {
        k: f"{k.replace('_', ' ')} {v.get('keywords', '')}"
        for k, v in TOPIC_KNOWLEDGE_BASE.items()
    }
    assert match_topic_tfidf("universal healthcare hospital insurance", topic_docs) == "healthcare"
    assert match_topic_tfidf("nuclear reactor uranium power plant", topic_docs) == "nuclear_energy"
    assert match_topic_tfidf("completely unrelated banana recipe", topic_docs) == "general"

    reply = _heuristic_chat_reply(
        messages=[
            {"role": "user", "content": "AI helps students learn faster in schools."},
            {"role": "assistant", "content": "What evidence proves your claim?"},
            {"role": "user", "content": "Because adaptive tutoring data shows test scores rise by 15 percent."},
        ],
        topic="AI in education",
    )
    assert "PROVED" in reply or "case context" in reply


def test_deep_argument_logic_rules_fire():
    assert len(DEBATE_RULES) >= 27

    strong_text = (
        "Although automation cuts costs, AI displaces entry-level workers because firms replace routine tasks. "
        "Studies show 30% of clerical roles are exposed, which outweighs short-term efficiency gains for consumers."
    )
    facts = extract_speech_facts(
        speech_id="deep1",
        text=strong_text,
        wpm=140,
        filler_count=0,
        hedging_count=0,
        premise_count=2,
        fallacy_count=0,
    )
    derived, _ = forward_chain(facts)
    assert ("empirical_warrant", "deep1") in derived
    assert ("comparative_weighing", "deep1") in derived
    assert ("impact_grounded", "deep1") in derived
    assert ("rebuttal_engaged", "deep1") in derived
    assert ("strong_burden_proof", "deep1") in derived
