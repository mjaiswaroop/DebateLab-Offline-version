"""Standalone Phase 2 query runner for testing 10 debate queries offline.

Run from `backend/`:
    .\\venv\\Scripts\\python.exe scripts\\run_phase2_queries.py
"""

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services.logic_engine import (
    backward_chain,
    extract_speech_facts,
    forward_chain,
    get_missing_info_followup,
    recognize_intent,
)
from app.services.offline_evaluator import offline_evaluator

SAMPLE_QUERIES = [
    ("1. Strong AI argument", "AI in education", "Artificial intelligence personalizes tutoring because adaptive software tracks student gaps. Therefore, schools should adopt AI assistants while enforcing strict student data privacy."),
    ("2. Climate missing warrant", "Climate policy", "We should transition to renewable energy immediately and shut down all coal plants."),
    ("3. Too brief (<20 words)", "Economy", "Lower taxes always help growth."),
    ("4. Ad hominem fallacy", "Democracy", "Politicians are corrupt liars who never care about voters because they only want power."),
    ("5. False dilemma fallacy", "Privacy", "Either we allow mass surveillance or we accept total chaos with no security."),
    ("6. Healthcare with warrant", "Universal healthcare", "Universal healthcare reduces preventable mortality because early screening catches chronic illness. Data from OECD countries proves preventive access lowers emergency costs."),
    ("7. Rephrased AI query", "Artificial intelligence regulation", "Since machine learning systems displace entry-level workers, governments should fund retraining programs. Evidence shows targeted reskilling stabilizes wages."),
    ("8. Out-of-domain query", "Cooking recipes", "Boil pasta for eight minutes and add olive oil with garlic."),
    ("9. Chat 'Why?' intent", "AI in education", "Why did you flag my argument?"),
    ("10. Chat delivery intent", "General", "Was my pacing and WPM too fast?"),
]


def main() -> None:
    print("=== CrossEx Phase 2 Offline Logic Engine: 10-Query Benchmark ===\n")
    for label, topic, text in SAMPLE_QUERIES:
        t0 = time.perf_counter()
        intent = recognize_intent(text)
        res = offline_evaluator.evaluate(text=text, topic=topic)
        facts = extract_speech_facts(
            speech_id="q",
            text=text,
            wpm=135,
            filler_count=len(res.delivery.filler_words),
            hedging_count=0,
            premise_count=len(res.logic.premises),
            fallacy_count=len(res.logic.fallacies),
        )
        derived, trace = forward_chain(facts)
        proved, _, _ = backward_chain(("round_competitive", "q"), set(facts))
        followup = get_missing_info_followup(derived, speech_id="q")
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        fired = ", ".join(s.rule_name for s in trace) or "none"
        print(f"[{label}] ({elapsed_ms:.2f} ms)")
        print(f"  Intent: {intent} | Score: {res.logic.argument_score} | Fallacies: {len(res.logic.fallacies)}")
        print(f"  Rules fired: {fired}")
        print(f"  round_competitive(q): {'PROVED' if proved else 'NOT PROVED'}")
        if followup:
            print(f"  Follow-up: {followup}")
        print()


if __name__ == "__main__":
    main()
