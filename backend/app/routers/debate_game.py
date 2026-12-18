import logging
import random
from typing import Any, Dict, List, Literal, Optional
from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field

from app.config import settings
from app.prompts import (
    STOP_WORDS,
    build_text_debate_prompt,
    check_topical_guard,
    extract_speech_noun_phrases,
)
from app.services.gemini import (
    GeminiEvaluator,
    GeminiLiveError,
    plain_prose,
    build_generation_config,
    describe_live_failure,
    get_evaluator,
)
from app.services.quote_verifier import verify_and_align_quotes
from app.services.logic_engine import (
    build_why_explanation,
    extract_speech_facts,
    forward_chain,
    get_missing_info_followup,
    match_topic_tfidf,
    recognize_intent,
)
from app.services.offline_evaluator import TOPIC_KNOWLEDGE_BASE, offline_evaluator

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/debate", tags=["debate-game"])


class TurnFallacy(BaseModel):
    type: str = Field(..., description="The fallacy name, e.g. 'false_dilemma'.")
    quote: str = Field(..., description="Verbatim excerpt from the speaker's text containing the fallacy.")
    explanation: str = Field(..., description="One sentence on why it is fallacious.")
    severity: Literal["minor", "moderate", "critical"] = Field(..., description="How damaging the flaw is.")
    fix: str = Field(..., description="How the speaker could repair it.")


class TextTurnModelOutput(BaseModel):
    """Schema Gemini must fill for a text debate turn."""

    opponent_speech: str = Field(
        ...,
        description=(
            "The counter-rebuttal spoken by the opposing debater. 85-135 words of "
            "plain prose - no Markdown, no headings, no bullet points, no bold. "
            "Must name the specific claim it answers, explain why that claim fails "
            "or is insufficient (mechanism, incentive, counter-example or weighing), "
            "and state what the speaker would still need to prove. Must quote the "
            "speaker's actual words. Must not invent statistics, laws, institutions "
            "or citations."
        ),
    )
    opponent_poi: str = Field(
        ...,
        description="One piercing Point of Information question (a single sentence).",
    )
    user_argument_score: int = Field(
        ..., description="Argument score from 0-100, calibrated to the rubric."
    )
    user_premises: List[str] = Field(
        ..., description="1-3 premises extracted from the speaker's text."
    )
    fallacies_flagged: List[TurnFallacy] = Field(
        ..., description="Fallacies that are literally verifiable in the speaker's text, else an empty list."
    )
    coaching_tip: str = Field(
        ...,
        description=(
            "One actionable coaching tip in plain prose that references the "
            "speaker's actual words. No Markdown, no bullet points."
        ),
    )


class TextDebateTurnRequest(BaseModel):
    topic: str
    difficulty: str = "intermediate"
    user_side: str = "government"  # "government" or "opposition"
    round_number: int = 1
    user_text: str
    history: List[Dict[str, str]] = []


class FallacyItem(BaseModel):
    type: str
    quote: str
    explanation: str
    severity: str
    fix: str
    verified: bool = True
    start_char: Optional[int] = None
    end_char: Optional[int] = None


class TextDebateTurnResponse(BaseModel):
    turn_number: int
    opponent_speech: str
    opponent_poi: str
    user_argument_score: Optional[int] = None
    user_premises: List[str]
    fallacies_flagged: List[FallacyItem]
    verified_fallacy_count: int = 0
    total_fallacy_count: int = 0
    coaching_tip: str
    model: str = "gemini-3.8-flash"
    is_demo: bool = False
    demo_reason: Optional[str] = None


class ClashResultItem(BaseModel):
    clash_name: str
    winner: str  # "user" | "opponent" | "draw"
    analysis: str


class SkillBreakdown(BaseModel):
    soundness: int
    responsiveness: int
    warrants: int
    fallacy_discipline: int
    impact_calculus: int


class VerdictClashModel(BaseModel):
    clash_name: str = Field(..., description="Name of the clash that decided the round.")
    winner: Literal["user", "opponent", "draw"] = Field(..., description="Who won the clash.")
    analysis: str = Field(..., description="Why that clash was won, in 2-4 sentences.")


class VerdictSkillBreakdownModel(BaseModel):
    soundness: int = Field(..., description="0-100 argument soundness.")
    responsiveness: int = Field(..., description="0-100 responsiveness to the motion.")
    warrants: int = Field(..., description="0-100 quality of warrants.")
    fallacy_discipline: int = Field(..., description="0-100 fallacy discipline.")
    impact_calculus: int = Field(..., description="0-100 comparative impact weighing.")


class VerdictModelOutput(BaseModel):
    """Schema Gemini must fill for the final ballot."""

    outcome: Literal["win", "loss", "close_split"]
    user_score: float = Field(..., description="The debater's total score, 0-100.")
    opponent_score: float = Field(..., description="The opponent's total score, 0-100.")
    speaker_rank: str = Field(..., description="Speaker rank and points, e.g. '1st Speaker - 84 points'.")
    rfd: str = Field(
        ...,
        description=(
            "Official Reason For Decision. Weigh the clashes against each other, "
            "state who carried which burden, and ground every claim in what was "
            "actually said. Do not invent statistics or citations."
        ),
    )
    clashes: List[VerdictClashModel] = Field(..., description="The decisive clashes of the round.")
    skill_breakdown: VerdictSkillBreakdownModel
    strongest_user_point: str = Field(..., description="The debater's strongest point.")
    opponent_best_blow: str = Field(..., description="The opponent's best argument.")
    key_coaching_advice: str = Field(..., description="The single most valuable coaching note.")


class DebateVerdictRequest(BaseModel):
    topic: str
    difficulty: str = "intermediate"
    user_side: str = "government"
    history: List[Dict[str, str]]


class DebateVerdictResponse(BaseModel):
    outcome: str  # "win" | "loss" | "close_split"
    user_score: float
    opponent_score: float
    speaker_rank: str
    rfd: str
    clashes: List[ClashResultItem]
    skill_breakdown: SkillBreakdown
    strongest_user_point: str
    opponent_best_blow: str
    key_coaching_advice: str
    model: str = "gemini-3.8-flash"
    is_demo: bool = False
    demo_reason: Optional[str] = None


def _extract_speech_noun_phrases(text: str) -> List[str]:
    return extract_speech_noun_phrases(text)


def _check_strong_topical_guard(reply: str, topic: str, user_text: str) -> tuple[bool, str]:
    return check_topical_guard(reply, topic, user_text)




def _heuristic_evaluate_text_turn(
    topic: str,
    user_side: str,
    round_num: int,
    user_text: str,
    reason: str = "No API key configured",
) -> TextDebateTurnResponse:
    """Topic-agnostic heuristic debate engine for offline or fallback turn evaluation.

    NEVER uses domain-specific jargon (e.g. regulatory, enforcement, jurisdiction).
    Always quotes/paraphrases the user's actual words and the exact motion string.
    Never invents scores: user_argument_score is set to None.
    Flags is_demo=True and sets demo_reason.
    """
    clean_user = user_text.strip()
    sentences = [s.strip() for s in clean_user.replace("\n", " ").split(".") if len(s.strip()) > 8]
    primary_claim = sentences[0] if sentences else (clean_user[:80] if clean_user else f"your stance on '{topic}'")
    if len(primary_claim) > 100:
        primary_claim = primary_claim[:97] + "..."

    opp_role = "Opposition" if user_side.lower() == "government" else "Government"

    premises = [f"Stance on '{topic[:45]}'"]
    if sentences:
        premises = [s[:90] for s in sentences[:2]]

    intent = recognize_intent(clean_user)
    fallacies = offline_evaluator.detect_fallacies(clean_user)
    turn_id = f"turn_{round_num}"
    speech_facts = extract_speech_facts(
        speech_id=turn_id,
        text=clean_user,
        wpm=135,
        filler_count=0,
        hedging_count=0,
        premise_count=len(premises),
        fallacy_count=len(fallacies),
    )
    derived_facts, rule_trace = forward_chain(speech_facts)
    followup = get_missing_info_followup(derived_facts, speech_id=turn_id)

    # Build a logical critique from the derived FOL conclusions
    logic_notes: List[str] = []
    if ("strong_burden_proof", turn_id) in derived_facts:
        logic_notes.append("Your causal warrant and stakeholder impact are well-structured (Rule R25), yet your opponent can still contest the trade-offs.")
    else:
        if ("needs_warrant", turn_id) in derived_facts:
            logic_notes.append("Logically, your claim lacks a causal warrant ('because'/'therefore', Rule R16).")
        if ("missing_empirical", turn_id) in derived_facts:
            logic_notes.append("No empirical data or precedent was cited to verify the premise (Rule R26).")
        if ("missing_comparative", turn_id) in derived_facts:
            logic_notes.append("You have not shown why this impact outweighs opposing harms (Rule R27).")
    if ("rebuttal_engaged", turn_id) in derived_facts:
        logic_notes.append("Good pre-emptive engagement with counter-perspectives (Rule R24).")
    logic_critique = " ".join(logic_notes)

    topic_docs = {
        k: f"{k.replace('_', ' ')} {v.get('keywords', '')}"
        for k, v in TOPIC_KNOWLEDGE_BASE.items()
    }
    matched_key = match_topic_tfidf(f"{topic} {clean_user}", topic_docs)
    matched_kb = TOPIC_KNOWLEDGE_BASE[matched_key]
    counters = matched_kb.get("counters") or [matched_kb["counter"]]
    counter_text = counters[(max(round_num, 1) - 1) % len(counters)]

    # Check if the user's message itself is completely off-topic / out-of-domain
    user_only_key = match_topic_tfidf(clean_user, topic_docs)
    topic_words = set(w for w in topic.lower().split() if len(w) > 2)
    user_words = set(w.strip("?.,!") for w in clean_user.lower().split() if len(w) > 2)
    has_debate_markers = (
        ("has_warrant", turn_id, True) in speech_facts
        or ("has_comparative", turn_id, True) in speech_facts
        or ("has_stakeholder", turn_id, True) in speech_facts
        or ("addresses_counter", turn_id, True) in speech_facts
        or bool(fallacies)
        or bool(
            __import__("re").search(
                r"\b(agree|disagree|argue|claim|should|would|must|cannot|wrong|right|prove|reason|impact)\b",
                clean_user,
                __import__("re").I,
            )
        )
    )
    is_off_topic = (
        user_only_key == "general"
        and not (topic_words & user_words)
        and not has_debate_markers
        and len(clean_user.split()) < 20
        and intent not in ("greeting", "ask_why")
    )

    if intent == "greeting":
        opp_speech = (
            f"Welcome to Round {round_num} on '{topic}'. State your opening claim and at least one "
            f"supporting warrant ('because...', 'data shows...') so I can adjudicate and rebut your case."
        )
        opp_poi = f"Opening Prompt: What is your primary contention as {user_side.title()} on '{topic}'?"
        tip = "Open with a clear claim + causal warrant (20+ words) to activate full FOL rule evaluation."
    elif intent == "ask_why":
        opp_speech = build_why_explanation(rule_trace, derived_facts, speech_id=f"turn_{round_num}")
        opp_poi = matched_kb["socratic"]
        tip = "Showing the First-Order Logic rule trace and backward-chaining proof for your turn."
    elif is_off_topic:
        opp_speech = (
            f"Out-of-domain / off-topic input: \"{primary_claim}\" does not address the motion '{topic}'. "
            f"As {opp_role}, I can only adjudicate arguments relevant to '{topic}'."
        )
        opp_poi = f"Please bring your argument back to '{topic}': what is your claim and supporting evidence?"
        tip = "Stay on-motion and provide a claim with a causal warrant ('because', 'therefore', 'data')."
    elif fallacies:
        f0 = fallacies[0]
        opp_speech = (
            f"Regarding '{topic}': your point \"{primary_claim}\" commits a {f0.type.value.replace('_', ' ')} "
            f"fallacy ({f0.explanation}). Beyond that flaw, {counter_text}"
        )
        opp_poi = matched_kb["socratic"] if round_num > 1 else (followup or matched_kb["socratic"])
        tip = f"Fix the {f0.type.value.replace('_', ' ')} fallacy: {f0.fix}"
    elif ("too_brief", turn_id) in derived_facts and ("needs_warrant", turn_id) in derived_facts:
        opp_speech = (
            f"Not a valid argument yet: \"{primary_claim}\" is a bare assertion on '{topic}' "
            f"(Rules R12 & R16: under 20 words and missing a causal warrant like 'because' or 'therefore'). "
            f"As {opp_role}, I cannot concede an unsubstantiated claim."
        )
        opp_poi = followup or matched_kb["socratic"]
        tip = (
            f"Matched topic '{matched_key}', but your turn failed R11 (substance) and R16 (warrant). "
            f"Expand with a reason ('because...') and concrete impact."
        )
    elif opp_role == "Opposition":
        opp_speech = (
            f"On '{topic}', you argue \"{primary_claim}\". {counter_text}"
            + (f" {logic_critique}" if logic_critique else "")
        )
        opp_poi = matched_kb["socratic"] if round_num > 1 else (followup or matched_kb["socratic"])
        tip = (
            f"Matched topic '{matched_key}'. {logic_critique or 'Strengthen your warrant'} "
            f"Unaddressed clash: {matched_kb['unaddressed'][round_num % len(matched_kb['unaddressed'])]}."
        )
    else:
        opp_speech = (
            f"As Government defending '{topic}', we contest \"{primary_claim}\". {counter_text}"
            + (f" {logic_critique}" if logic_critique else "")
        )
        opp_poi = matched_kb["socratic"] if round_num > 1 else (followup or matched_kb["socratic"])
        tip = (
            f"Matched topic '{matched_key}'. {logic_critique or 'Challenge the affirmative impact'} "
            f"Unaddressed clash: {matched_kb['unaddressed'][round_num % len(matched_kb['unaddressed'])]}."
        )

    if rule_trace:
        fired = ", ".join(s.rule_name for s in rule_trace[:4])
        tip = f"[Rules fired: {fired}] {tip}"

    flagged_items = [
        TurnFallacy(
            type=f.type.value,
            quote=f.quote,
            explanation=f.explanation,
            severity=f.severity,
            fix=f.fix,
            verified=True,
        )
        for f in fallacies
    ]

    return TextDebateTurnResponse(
        turn_number=round_num,
        opponent_speech=opp_speech,
        opponent_poi=opp_poi,
        user_argument_score=None,
        user_premises=premises,
        fallacies_flagged=flagged_items,
        verified_fallacy_count=len(flagged_items),
        total_fallacy_count=len(flagged_items),
        coaching_tip=tip,
        model="heuristic-demo",
        is_demo=True,
        demo_reason=reason,
    )


def _heuristic_generate_verdict(
    topic: str,
    user_side: str,
    history: List[Dict[str, str]],
    reason: str = "No API key configured",
) -> DebateVerdictResponse:
    """Generates a First-Order Logic grounded Chief Adjudicator RFD and ballot outcome."""
    user_turns = [h for h in history if h.get("speaker") in ("user", user_side.lower())]
    turns_count = len(user_turns)
    combined_text = " ".join(h.get("text", "").strip() for h in user_turns).strip()
    sentences = [s.strip() for s in combined_text.replace("\n", " ").split(".") if len(s.strip()) > 8]

    fallacies = offline_evaluator.detect_fallacies(combined_text) if combined_text else []
    facts = extract_speech_facts(
        speech_id="match",
        text=combined_text,
        wpm=135,
        filler_count=0,
        hedging_count=0,
        premise_count=len(sentences),
        fallacy_count=len(fallacies),
    )
    derived, trace = forward_chain(facts)

    # Compute honest skill breakdown from derived FOL predicates
    soundness = 58 + (15 if ("has_substance", "match") in derived else 0) + (12 if ("logic_clean", "match") in derived else -12 * len(fallacies))
    responsiveness = min(55 + turns_count * 6 + (15 if ("rebuttal_engaged", "match") in derived else 0), 92)
    warrants = 52 + (18 if ("has_warrant", "match", True) in facts else 0) + (16 if ("empirical_warrant", "match") in derived else 0)
    fallacy_discipline = max(40, 92 - len(fallacies) * 18)
    impact_calculus = 54 + (16 if ("comparative_weighing", "match") in derived else 0) + (14 if ("impact_grounded", "match") in derived else 0)

    clamp = lambda v: max(30, min(95, int(v)))
    skills = SkillBreakdown(
        soundness=clamp(soundness),
        responsiveness=clamp(responsiveness),
        warrants=clamp(warrants),
        fallacy_discipline=clamp(fallacy_discipline),
        impact_calculus=clamp(impact_calculus),
    )
    avg_skill = (skills.soundness + skills.responsiveness + skills.warrants + skills.fallacy_discipline + skills.impact_calculus) / 5.0
    user_score = round(avg_skill, 1)
    opponent_score = 74.0

    if user_score >= opponent_score + 3.0:
        outcome = "win"
        rank = "1st Speaker • High Speaker Points"
    elif user_score <= opponent_score - 3.0:
        outcome = "loss"
        rank = "Needs Warrant & Impact Refinement"
    else:
        outcome = "close_split"
        rank = "Varsity Debater"

    fired_rules = ", ".join(s.rule_name for s in trace[:6]) or "none"
    rfd = (
        f"Chief Adjudicator Ruling on '{topic}':\n\n"
        f"Across {max(1, turns_count)} user turns, the offline First-Order Logic engine fired rules [{fired_rules}]. "
        + (
            "Your case established causal warrants and stakeholder impact (Rule R25)."
            if ("strong_burden_proof", "match") in derived
            else "To win decisively, pair causal warrants ('because'/'therefore') with empirical evidence and comparative impact weighing."
        )
    )

    clashes = [
        ClashResultItem(
            clash_name="Comparative Standards & Impact Calculus",
            winner="user" if ("comparative_weighing", "match") in derived else "opponent",
            analysis=(
                "You explicitly weighed impacts comparatively (Rule R22)."
                if ("comparative_weighing", "match") in derived
                else "Missing explicit comparative weighing against opposing harms (Rule R27)."
            ),
        ),
        ClashResultItem(
            clash_name="Evidentiary Substantiation & Warrants",
            winner="user" if ("empirical_warrant", "match") in derived and not fallacies else ("opponent" if fallacies else "draw"),
            analysis=(
                "Empirical backing provided without logical fallacies (Rules R15, R21)."
                if ("empirical_warrant", "match") in derived and not fallacies
                else "Claims needed stronger empirical backing or fallacy cleanup (Rules R14/R26)."
            ),
        ),
        ClashResultItem(
            clash_name="Responsiveness to Points of Information (POI)",
            winner="user" if ("rebuttal_engaged", "match") in derived or turns_count >= 3 else "draw",
            analysis="Evaluated across multi-turn counter-engagement and round persistence.",
        ),
    ]

    strongest = (
        user_turns[-1].get("text", "")[:120]
        if user_turns and user_turns[-1].get("text", "").strip()
        else f"Opening engagement on '{topic[:40]}'."
    )

    return DebateVerdictResponse(
        outcome=outcome,
        user_score=user_score,
        opponent_score=opponent_score,
        speaker_rank=rank,
        rfd=rfd,
        clashes=clashes,
        skill_breakdown=skills,
        strongest_user_point=strongest,
        opponent_best_blow="Opposition challenge on comparative benchmarks and lack of empirical warrants.",
        key_coaching_advice=(
            "Repair flagged fallacies and add empirical data + comparative weighing ('outweighs', 'more than')."
            if outcome != "win"
            else "Strong round! Keep sharpening pre-emptive rebuttal against opposition trade-offs."
        ),
        model="fol-offline-adjudicator",
        is_demo=True,
        demo_reason=reason,
    )


TEXT_TURN_SYSTEM_INSTRUCTION = (
    "You are a collegiate parliamentary debater competing in an official round, "
    "and an expert adjudicator grading the speech you are answering. "
    "You argue the opposing side of the motion while you are speaking as that "
    "side, and you grade the other speaker honestly while you are adjudicating. "
    "You never flatter, never hedge, and never invent facts. "
    "Do not state statistics, studies, laws, agencies or citations that you have "
    "not been given. When you want evidence the speaker has not supplied, name "
    "the evidence gap instead. Every claim you make about the speaker must be "
    "checkable against the words they actually used."
)


VERDICT_SYSTEM_INSTRUCTION = (
    "You are the Chief Adjudicator of a National Parliamentary Debate "
    "Championship, awarding an official ballot. You weigh the clashes against "
    "each other and state who carried which burden. You never flatter, and you "
    "never invent statistics, studies, citations, laws or institutions that were "
    "not in the transcript. If a speaker failed to substantiate a claim, you say "
    "so. Every judgement you make must be traceable to what the speakers "
    "actually said."
)


def _parse_turn_payload(res: Any, text: str) -> Dict[str, Any]:
    """Reads the turn payload, preferring structured output over string surgery."""
    parsed = getattr(res, "parsed", None)
    if isinstance(parsed, BaseModel):
        return parsed.model_dump()

    import json

    json_body = _extract_json_block(text)
    return json.loads(json_body)


def _extract_json_block(text: str) -> str:
    """Extracts JSON substring safely from markdown fenced code blocks or raw response."""
    cleaned = text.strip()
    if "```" in cleaned:
        parts = cleaned.split("```")
        for part in parts:
            p = part.strip()
            if p.startswith("json"):
                p = p[4:].strip()
            if p.startswith("{") and p.endswith("}"):
                return p
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        return cleaned[start : end + 1]
    return cleaned


@router.post("/text-turn", response_model=TextDebateTurnResponse)
async def submit_text_debate_turn(
    req: TextDebateTurnRequest,
    x_gemini_api_key: Optional[str] = Header(None, alias="X-Gemini-Api-Key"),
    evaluator: GeminiEvaluator = Depends(get_evaluator),
):
    """Processes a text debate turn, providing adversarial opposition rebuttal and logic diagnostics."""
    client = None if settings.offline_mode else evaluator.get_client(x_gemini_api_key)
    if not client:
        reason = "Offline mode enabled" if settings.offline_mode else "No API key configured"
        logger.info(
            "Debate turn processed: path=fallback, reason=%s, motion=%s, round=%d, difficulty=%s",
            reason,
            req.topic,
            req.round_number,
            req.difficulty,
        )
        return _heuristic_evaluate_text_turn(
            topic=req.topic,
            user_side=req.user_side,
            round_num=req.round_number,
            user_text=req.user_text,
            reason=reason,
        )

    # Live Gemini Evaluation
    user_role = "Government" if req.user_side.lower() == "government" else "Opposition"
    opp_role = "Opposition" if req.user_side.lower() == "government" else "Government"

    prompt = build_text_debate_prompt(
        topic=req.topic,
        difficulty=req.difficulty,
        user_side=req.user_side,
        round_number=req.round_number,
        user_text=req.user_text,
        history=req.history,
    )


    attempts = 0
    max_attempts = 2
    current_prompt = prompt

    while attempts < max_attempts:
        attempts += 1
        try:
            res = await evaluator.generate(
                client,
                contents=current_prompt,
                config_factory=lambda model: build_generation_config(
                    model,
                    system_instruction=TEXT_TURN_SYSTEM_INSTRUCTION,
                    response_mime_type="application/json",
                    response_schema=TextTurnModelOutput,
                ),
                client_key=x_gemini_api_key,
            )
            text = res.text or ""
            if not text.strip():
                if attempts < max_attempts:
                    current_prompt = "CRITICAL: Response was empty. " + prompt
                    continue
                logger.info(
                    "Debate turn processed: path=fallback, reason=empty response, motion=%s, round=%d, difficulty=%s",
                    req.topic, req.round_number, req.difficulty
                )
                return _heuristic_evaluate_text_turn(
                    topic=req.topic,
                    user_side=req.user_side,
                    round_num=req.round_number,
                    user_text=req.user_text,
                    reason="Empty response from Gemini",
                )

            data = _parse_turn_payload(res, text)

            opponent_speech = data.get("opponent_speech", "").strip()
            if not opponent_speech:
                if attempts < max_attempts:
                    continue
                logger.info(
                    "Debate turn processed: path=fallback, reason=schema validation failure, motion=%s, round=%d, difficulty=%s",
                    req.topic, req.round_number, req.difficulty
                )
                return _heuristic_evaluate_text_turn(
                    topic=req.topic,
                    user_side=req.user_side,
                    round_num=req.round_number,
                    user_text=req.user_text,
                    reason="Schema validation failure",
                )

            # Server-side stronger guard: motion overlap AND user speech noun phrase overlap
            guard_passed, guard_reason = _check_strong_topical_guard(opponent_speech, req.topic, req.user_text)
            if not guard_passed:
                logger.warning(
                    "Topical guard failed on attempt %d: %s for motion: '%s'. Retrying with strict grounding.",
                    attempts, guard_reason, req.topic
                )
                if attempts < max_attempts:
                    current_prompt = (
                        f"CRITICAL GROUNDING ERROR: Your previous response failed the topical guard: {guard_reason}.\n"
                        f"You MUST directly reference the motion '{req.topic}' AND address the user's specific claims/noun phrases.\n\n"
                        + prompt
                    )
                    continue
                else:
                    logger.error(
                        "Topical guard rejected the reply (%s) (motion=%s, round=%d)",
                        guard_reason,
                        req.topic,
                        req.round_number,
                    )
                    raise HTTPException(
                        status_code=502,
                        detail=(
                            "The adjudicator's reply did not engage the motion or the "
                            f"speaker's argument ({guard_reason}). Please try again."
                        ),
                    )

            # Success with live Gemini
            raw_fallacies = data.get("fallacies_flagged", [])
            verified_fallacies, verified_count, total_count = verify_and_align_quotes(
                req.user_text, raw_fallacies
            )

            raw_score = data.get("user_argument_score")
            parsed_score: Optional[int] = None
            if raw_score is not None:
                try:
                    parsed_score = int(raw_score)
                except (ValueError, TypeError):
                    parsed_score = 45

            logger.info(
                "Debate turn processed: path=gemini, reason=none, motion=%s, round=%d, difficulty=%s",
                req.topic, req.round_number, req.difficulty
            )

            return TextDebateTurnResponse(
                turn_number=req.round_number,
                opponent_speech=plain_prose(opponent_speech),
                opponent_poi=plain_prose(
                    data.get("opponent_poi", f"How do you justify this standard on '{req.topic}'?")
                ),
                user_argument_score=parsed_score,
                user_premises=[plain_prose(p) for p in data.get("user_premises", [f"Claim regarding '{req.topic[:40]}'"])],
                fallacies_flagged=[FallacyItem(**vf) for vf in verified_fallacies],
                verified_fallacy_count=verified_count,
                total_fallacy_count=total_count,
                coaching_tip=plain_prose(
                    data.get("coaching_tip", "Deepen evidentiary warrants to substantiate claims.")
                ),
                model=evaluator.active_model(x_gemini_api_key),
                is_demo=False,
                demo_reason=None,
            )
        except Exception as e:
            if attempts < max_attempts:
                logger.warning(f"Live Gemini attempt {attempts} failed: {e}. Retrying...")
                continue
            # A key IS configured but Gemini failed. Serving the generic
            # heuristic here made a broken connection look like a real
            # (but nonsensical) reply, so surface the actual reason instead.
            logger.error("Live Gemini text-turn failed: %s", e, exc_info=True)
            raise HTTPException(
                status_code=502,
                detail=describe_live_failure(e),
            ) from e


@router.post("/verdict", response_model=DebateVerdictResponse)
async def generate_debate_verdict(
    req: DebateVerdictRequest,
    x_gemini_api_key: Optional[str] = Header(None, alias="X-Gemini-Api-Key"),
    evaluator: GeminiEvaluator = Depends(get_evaluator),
):
    """Synthesizes the entire text debate into an official collegiate Chief Adjudicator ballot."""
    client = None if settings.offline_mode else evaluator.get_client(x_gemini_api_key)
    if not client:
        reason = "Offline mode enabled" if settings.offline_mode else "No API key configured"
        return _heuristic_generate_verdict(
            topic=req.topic,
            user_side=req.user_side,
            history=req.history,
            reason=reason,
        )

    prompt = (
        f"You are the Chief Adjudicator of a National Parliamentary Debate Championship.\n"
        f"DEBATE MOTION: {req.topic}\n"
        f"DEBATER SIDE: {req.user_side}\n"
        f"FULL MATCH TRANSCRIPT:\n"
        + "\n".join(f"[{h.get('speaker', '').upper()}]: {h.get('text', '')}" for h in req.history)
        + "\n\nSynthesize the complete debate into an official judicial ruling.\n"
        "Return ONLY a JSON object with:\n"
        "{\n"
        '  "outcome": "win" or "loss" or "close_split",\n'
        '  "user_score": 85.5,\n'
        '  "opponent_score": 81.0,\n'
        '  "speaker_rank": "1st Speaker • High Speaker Points",\n'
        '  "rfd": "Official Chief Adjudicator Reason For Decision analyzing clash and comparative burdens...",\n'
        '  "clashes": [\n'
        '    {"clash_name": "...", "winner": "user"|"opponent"|"draw", "analysis": "..."}\n'
        '  ],\n'
        '  "skill_breakdown": {\n'
        '    "soundness": 88,\n'
        '    "responsiveness": 84,\n'
        '    "warrants": 86,\n'
        '    "fallacy_discipline": 90,\n'
        '    "impact_calculus": 87\n'
        '  },\n'
        '  "strongest_user_point": "...",\n'
        '  "opponent_best_blow": "...",\n'
        '  "key_coaching_advice": "..."\n'
        "}"
    )

    try:
        res = await evaluator.generate(
            client,
            contents=prompt,
            config_factory=lambda model: build_generation_config(
                model,
                system_instruction=VERDICT_SYSTEM_INSTRUCTION,
                response_mime_type="application/json",
                response_schema=VerdictModelOutput,
            ),
            client_key=x_gemini_api_key,
        )
        parsed = getattr(res, "parsed", None)
        if isinstance(parsed, BaseModel):
            data = parsed.model_dump()
        else:
            import json

            text = res.text or ""
            data = json.loads(_extract_json_block(text))

        return DebateVerdictResponse(
            outcome=data.get("outcome", "win"),
            user_score=float(data.get("user_score", 0)),
            opponent_score=float(data.get("opponent_score", 0)),
            speaker_rank=data.get("speaker_rank", "1st Speaker"),
            rfd=data.get("rfd", ""),
            clashes=[
                ClashResultItem(**c)
                for c in data.get("clashes", [])
            ],
            skill_breakdown=SkillBreakdown(**data["skill_breakdown"]),
            strongest_user_point=data.get("strongest_user_point", ""),
            opponent_best_blow=data.get("opponent_best_blow", ""),
            key_coaching_advice=data.get("key_coaching_advice", ""),
            model=evaluator.active_model(x_gemini_api_key),
            is_demo=False,
            demo_reason=None,
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Live Gemini verdict generation failed: %s", e, exc_info=True)
        raise HTTPException(
            status_code=502,
            detail=describe_live_failure(e),
        ) from e
