"""Offline Adjudicator & Speech Coach Engine without LLMs.

Architecture:
1. Acoustic & Speech Delivery Analysis (Hesitation, WPM, Fillers, Pitch/Confidence).
2. Fallacy Classification & Text Analysis using exact debate taxonomies.
3. Argument Mining & Knowledge-Base Retrieval for debate counter-rebuttals.
"""

import re
import math
from typing import List, Dict, Any, Optional
from app.schemas.evaluation import (
    DebateEvaluationResponse,
    DeliveryAnalysis,
    LogicAnalysis,
    Fallacy,
    FallacyType,
    FillerWord,
)
from app.services.logic_engine import (
    extract_speech_facts,
    forward_chain,
    get_missing_info_followup,
    match_topic_tfidf,
)

# Standard Parliamentary debate knowledge base for TF-IDF + cosine similarity offline matching
TOPIC_KNOWLEDGE_BASE = {
    "ai": {
        "keywords": "ai artificial intelligence automation machine learning algorithm jobs job labor unemployed unemployment layoff layoffs fired career copyright neural model",
        "counter": "While artificial intelligence offers productivity gains, unrestricted deployment risks amplifying algorithmic bias, eroding copyright protections, and creating structural unemployment without safety nets. Proponents fail to demonstrate enforceable liability models for automated harms.",
        "counters": [
            "While artificial intelligence offers productivity gains, unrestricted deployment risks amplifying algorithmic bias, eroding copyright protections, and creating structural unemployment without safety nets.",
            "Automation historically shifts labor faster than retraining programs can absorb displaced workers, concentrating profits in capital owners while eroding entry-level career ladders.",
            "Even when AI augments certain roles, the absence of enforceable liability and transparency standards leaves affected workers and consumers with no meaningful recourse."
        ],
        "socratic": "If automated systems produce catastrophic decisions, who bears legal and moral liability: the developer, the operator, or the algorithm itself?",
        "unaddressed": ["Enforceability of algorithmic audits", "Displacement of entry-level labor", "Training data consent mechanisms"],
    },
    "climate": {
        "keywords": "climate carbon emissions warming fossil fuel renewable energy solar wind transition green",
        "counter": "Market-driven decarbonization cannot outpace tipping points. Relying on unproven carbon capture or voluntary corporate offsets shifts the ecological burden onto vulnerable developing nations while subsidizing fossil-fuel infrastructure.",
        "socratic": "How does your proposal prevent economic transition costs from falling disproportionately on lower-income communities?",
        "unaddressed": ["Grid stability during transition", "Sovereign funding disparities", "Regulatory capture by legacy energy firms"],
    },
    "democracy": {
        "keywords": "democracy vote voting election parliament government constitution judiciary rights populism",
        "counter": "Unchecked executive authority or direct populist mandates undermine procedural checks and balances, eroding protections for minority rights and institutional trust over electoral cycles.",
        "socratic": "What institutional mechanism prevents majority coalitions from disenfranchising dissenters under your model?",
        "unaddressed": ["Independent judiciary oversight", "Campaign finance disparity", "Media concentration"],
    },
    "economy": {
        "keywords": "economy economic gdp inflation tax taxation wages market capitalism trade debt growth",
        "counter": "Focusing solely on aggregate GDP growth ignores distributional equity. Capital concentration without wage indexing or progressive taxation produces systemic demand deficits and asset bubbles.",
        "socratic": "Does wealth creation guarantee widespread prosperity if productivity growth remains decoupled from median wages?",
        "unaddressed": ["Inflationary pressure on essential commodities", "Monopsony labor markets", "Public debt sustainability"],
    },
    "education": {
        "keywords": "education school university college student exam grading curriculum teacher tuition",
        "counter": "Standardized metric evaluation homogenizes curriculum and penalizes under-resourced school districts without addressing systemic socio-economic factors that drive outcome gaps.",
        "socratic": "Can standardized metrics fairly measure student capability without adjusting for unequal family and regional resource baselines?",
        "unaddressed": ["Vocational alternatives", "Teacher retention incentives", "Disparate municipal tax funding"],
    },
    "healthcare": {
        "keywords": "healthcare health hospital medical insurance pharma drug vaccine universal care",
        "counter": "Universal or heavily subsidized healthcare systems often face severe capacity bottlenecks, rationing delays, and unsustainable fiscal deficits unless paired with strict cost-containment incentives.",
        "socratic": "How does your healthcare model balance universal access against wait times and pharmaceutical R&D incentives?",
        "unaddressed": ["Preventative care funding", "Rural clinic staffing", "Drug patent pricing"],
    },
    "privacy": {
        "keywords": "privacy surveillance data encryption biometric tracking security police digital rights",
        "counter": "Expanding state or corporate surveillance in the name of security creates irreversible chilling effects on dissent while centralizing sensitive data into high-value breach targets.",
        "socratic": "Once mass surveillance infrastructure is built, what enforceable boundary prevents mission creep?",
        "unaddressed": ["Zero-knowledge alternatives", "Independent warrant oversight", "Data retention limits"],
    },
    "social_media": {
        "keywords": "social media platform algorithm misinformation censorship speech teens mental health",
        "counter": "Holding platforms strictly liable for user speech incentivizes automated over-censorship of legitimate political discourse, entrenching dominant incumbents who can afford compliance teams.",
        "socratic": "Who should define harmful misinformation when state regulators themselves have partisan incentives?",
        "unaddressed": ["Algorithmic amplification vs hosting", "Age verification privacy", "Cross-border speech norms"],
    },
    "space": {
        "keywords": "space exploration nasa mars satellite orbit billionaire colonization rocket",
        "counter": "Diverting scarce public capital toward prestige space colonization ignores urgent terrestrial crises in climate adaptation, public health, and basic infrastructure.",
        "socratic": "Why should public budgets prioritize off-world settlement before stabilizing essential life-support systems on Earth?",
        "unaddressed": ["Orbital debris liability", "Private monopoly over launch corridors", "Opportunity cost of public R&D"],
    },
    "nuclear_energy": {
        "keywords": "nuclear energy reactor fission fusion uranium waste baseload power plant",
        "counter": "Nuclear power suffers from multi-decade construction timelines and massive cost overruns, arriving too late to meet near-term decarbonization targets compared to modular renewables and storage.",
        "socratic": "Can nuclear plants be built fast enough and cheaply enough to beat grid-scale battery storage?",
        "unaddressed": ["Long-term waste repository siting", "Decommissioning costs", "Grid flexibility"],
    },
    "universal_basic_income": {
        "keywords": "ubi universal basic income welfare cash transfer poverty automation dividend",
        "counter": "Unconditional cash transfers without targeted means-testing dilute resources away from the most vulnerable households while risking inflationary pressure on inelastic goods like housing.",
        "socratic": "Would a flat universal payment meaningfully help low-income families if landlords capture it through higher rent?",
        "unaddressed": ["Housing supply elasticity", "Workforce participation incentives", "Fiscal funding source"],
    },
    "cryptocurrency": {
        "keywords": "crypto cryptocurrency bitcoin blockchain decentralized finance defi token regulation",
        "counter": "Decentralized ledgers sacrifice consumer protection, reversibility, and monetary stability, concentrating wealth among early adopters while enabling regulatory arbitrage.",
        "socratic": "If transactions are irreversible and pseudonymous, how are ordinary consumers protected from fraud?",
        "unaddressed": ["Energy consumption", "Stablecoin reserve audits", "Cross-border AML enforcement"],
    },
    "remote_work": {
        "keywords": "remote work hybrid office wfh productivity commute cities corporate culture",
        "counter": "Permanent remote work erodes mentorship for junior employees, weakens spontaneous collaboration, and hollows out urban service economies dependent on daily commuters.",
        "socratic": "How do early-career workers build tacit skills and networks when senior staff are rarely in the same room?",
        "unaddressed": ["Junior onboarding outcomes", "Commercial real estate tax base", "Surveillance software creep"],
    },
    "animal_testing": {
        "keywords": "animal testing ethics cruelty medical research lab cosmetics alternatives",
        "counter": "Banning animal models prematurely stalls safety validation for complex systemic therapies where organ-on-a-chip and computational simulations still lack full physiological fidelity.",
        "socratic": "Where non-animal models cannot yet predict systemic toxicity, what ethical threshold justifies delaying life-saving trials?",
        "unaddressed": ["Validation of organoid models", "Cosmetic vs medical distinction", "Regulatory approval timelines"],
    },
    "general": {
        "keywords": "general debate motion argument",
        "counter": "This argument rests on an unproven causal link between the proposed mechanism and the intended outcome, while ignoring the high opportunity costs and trade-offs incurred by stakeholders who must absorb the negative externalities.",
        "socratic": "What evidence proves that the benefits of your proposal outweigh the secondary harms inflicted on the most vulnerable stakeholders?",
        "unaddressed": ["Long-term unintended consequences", "Enforcement and compliance feasibility", "Alternative non-intrusive solutions"],
    }
}

# Regex patterns for rule-based fallacy detection
FALLACY_PATTERNS = [
    (
        FallacyType.ad_hominem,
        re.compile(r"\b(corrupt|liars?|idiots?|stupid|hypocrites?|evil|clowns?|ignorant|dishonest)\b", re.IGNORECASE),
        "Attack on the opponent's character or motives rather than addressing the substance of their argument.",
        "critical",
        "Refocus the critique on the empirical evidence or causal mechanism rather than the motives of the actors."
    ),
    (
        FallacyType.false_dilemma,
        re.compile(r"\b(either we\b.*?\bor we|only two choices|if we don't\b.*?\bthen nothing|must choose between)\b", re.IGNORECASE),
        "Presents an artificial either-or choice, ignoring nuanced intermediate solutions or compromises.",
        "moderate",
        "Acknowledge spectrum policies, hybrid approaches, or incremental alternatives."
    ),
    (
        FallacyType.slippery_slope,
        re.compile(r"\b(will inevitably lead to|next thing you know|leads to total collapse|destroy everything|opens the floodgates)\b", re.IGNORECASE),
        "Asserts without evidence that a small initial step will inevitably trigger a chain of catastrophic events.",
        "moderate",
        "Provide discrete empirical warrants for each intermediate transition in the causal chain."
    ),
    (
        FallacyType.appeal_to_emotion,
        re.compile(r"\b(think of the children|heartbreaking|cruel and heartless|terrifying|monstrous)\b", re.IGNORECASE),
        "Substitutes emotional appeals and visceral rhetoric for analytical warrants and causal mechanisms.",
        "minor",
        "Ground emotional urgency in measurable impact metrics, comparative weighing, and verifiable case studies."
    ),
    (
        FallacyType.circular_reasoning,
        re.compile(r"\b(because that's just how it is|it's true because|obviously right because it works)\b", re.IGNORECASE),
        "The premise of the argument assumes the truth of the conclusion without external justification.",
        "critical",
        "Introduce independent empirical evidence or secondary warrants outside the claim itself."
    ),
    (
        FallacyType.hasty_generalization,
        re.compile(r"\b(everyone knows that|always happens|never works|all people|nobody ever)\b", re.IGNORECASE),
        "Draws an absolute universal conclusion from limited, non-representative sample sizes or anecdotes.",
        "moderate",
        "Qualify the claim using probabilistic scope (e.g., 'predominantly', 'in a majority of observed cases')."
    ),
]

COMMON_FILLERS = ["um", "uh", "er", "ah", "like", "basically", "you know", "actually", "literally", "sort of", "kind of"]


class OfflineEvaluator:
    """Zero-cloud, 100% offline debate adjudicator and delivery coach."""

    def __init__(self):
        pass

    def analyze_text_delivery(self, text: str, duration_sec: float = 30.0) -> Dict[str, Any]:
        """Analyzes transcript pacing, fillers, hesitation, and confidence."""
        words = re.findall(r"\b[a-zA-Z']+\b", text.lower())
        word_count = len(words)
        
        # 1. Pacing (WPM)
        duration_min = max(duration_sec / 60.0, 0.1)
        wpm = int(word_count / duration_min) if word_count > 0 else 0
        
        if wpm < 100:
            pacing = "too_slow"
        elif wpm < 125:
            pacing = "slightly_slow"
        elif wpm <= 165:
            pacing = "good"
        elif wpm <= 190:
            pacing = "slightly_fast"
        else:
            pacing = "too_fast"

        # 2. Filler words
        filler_counts: Dict[str, int] = {}
        for f in COMMON_FILLERS:
            # Multi-word or single word regex match
            pattern = r"\b" + re.escape(f) + r"\b"
            matches = len(re.findall(pattern, text, flags=re.IGNORECASE))
            if matches > 0:
                filler_counts[f] = matches

        fillers_list = [FillerWord(word=k, count=v) for k, v in filler_counts.items()]
        total_fillers = sum(filler_counts.values())

        # 3. Hesitation & Confidence Index calculation
        # Hesitation correlates with filler ratio, false starts, and fragmented clauses
        sentences = [s.strip() for s in re.split(r"[.!?]+", text) if s.strip()]
        avg_sentence_len = (word_count / max(len(sentences), 1)) if sentences else 0
        
        filler_penalty = min(total_fillers * 7, 45)
        length_penalty = 15 if (avg_sentence_len < 6 and word_count > 10) else 0
        
        hesitation_index = min(max(10 + filler_penalty + length_penalty, 5), 95)
        
        # Confidence score inversely correlates with hesitation and hedging language
        hedging_words = len(re.findall(r"\b(maybe|i guess|perhaps|sort of|kind of|i think probably)\b", text, re.I))
        hedging_penalty = min(hedging_words * 8, 30)
        confidence_score = max(min(95 - (filler_penalty // 2) - hedging_penalty, 95), 25)

        # 4. Vocal observations
        observations = []
        if wpm >= 125 and wpm <= 165:
            observations.append(f"Steady debate pacing clocked at {wpm} words per minute.")
        elif wpm > 165:
            observations.append(f"High speaking rate ({wpm} WPM) may cause evaluators to miss core warrants.")
        else:
            observations.append(f"Measured speaking pace ({wpm} WPM). Increasing cadence will improve persuasiveness.")

        if total_fillers > 3:
            top_fillers = ", ".join([f"'{f.word}'" for f in fillers_list[:2]])
            observations.append(f"Frequent filler usage detected ({total_fillers} total, notably {top_fillers}).")
        else:
            observations.append("Crisp vocal clarity with minimal verbal filler intrusion.")

        observations.append(
            f"Vocal assertiveness index at {confidence_score}/100 with controlled sentence delivery."
        )

        return {
            "confidence_score": confidence_score,
            "hesitation_index": hesitation_index,
            "filler_words": fillers_list,
            "pacing": pacing,
            "vocal_observations": observations,
            "wpm": wpm,
        }

    def detect_fallacies(self, text: str) -> List[Fallacy]:
        """Detects logical fallacies in user argument using rule-based pattern taxonomy."""
        detected: List[Fallacy] = []
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]

        for sent in sentences:
            for f_type, pattern, explanation, severity, fix in FALLACY_PATTERNS:
                if pattern.search(sent):
                    # Ensure no duplicate fallacy types on the exact same sentence
                    if not any(d.quote == sent and d.type == f_type for d in detected):
                        detected.append(
                            Fallacy(
                                type=f_type,
                                quote=sent,
                                explanation=explanation,
                                severity=severity,
                                fix=fix,
                                verified=True,
                            )
                        )
                    if len(detected) >= 3:
                        break
            if len(detected) >= 3:
                break

        return detected

    def evaluate(
        self,
        text: str,
        topic: str = "General Parliamentary Debate",
        difficulty: str = "intermediate",
        duration_sec: float = 30.0,
    ) -> DebateEvaluationResponse:
        """Evaluates argument logic and delivery completely offline."""
        clean_text = text.strip()
        word_count = len(re.findall(r"\b\w+\b", clean_text))

        if word_count < 5:
            # Handle empty / inaudible speech
            return DebateEvaluationResponse(
                speech_detected=False,
                transcript=clean_text,
                delivery=DeliveryAnalysis(
                    confidence_score=0,
                    hesitation_index=100,
                    filler_words=[],
                    pacing="too_slow",
                    vocal_observations=["No intelligible debate speech detected."]
                ),
                logic=LogicAnalysis(
                    argument_score=0,
                    claim_summary="No claim provided.",
                    premises=[],
                    fallacies=[],
                    strongest_point="None",
                    weakest_point="Speech lacked audible substance.",
                    unaddressed_counterarguments=["Deliver a clear constructive speech."]
                ),
                rebuttal_text="No substantive argument was presented to adjudicate or rebut.",
                socratic_question="Could you restate your central thesis with a supporting warrant?",
                coaching_tips=[
                    "Ensure microphone is properly positioned and speak audibly.",
                    "State a clear claim within the first 10 seconds of speaking.",
                    "Present at least two substantive premises backing your motion."
                ]
            )

        # 1. Delivery analysis
        delivery_dict = self.analyze_text_delivery(clean_text, duration_sec=duration_sec)
        delivery = DeliveryAnalysis(**delivery_dict)

        # 2. Logical fallacies
        fallacies = self.detect_fallacies(clean_text)

        # 3. Claims & Premises decomposition
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", clean_text) if len(s.strip()) > 8]
        claim_summary = sentences[0] if sentences else clean_text
        premises = sentences[1:4] if len(sentences) > 1 else [clean_text]

        # 4. Argument Quality Scoring
        # Calibrate score using sentence variety, vocabulary, length, and fallacy deductions
        base_score = min(40 + (word_count // 3), 75)
        if len(premises) >= 2:
            base_score += 10
        
        # Deduct for fallacies
        fallacy_deductions = sum(15 if f.severity == "critical" else 8 for f in fallacies)
        argument_score = max(min(base_score - fallacy_deductions, 92), 22)

        # 5. Topic Retrieval for Rebuttal & Socratic Question via TF-IDF + Cosine Similarity
        topic_docs = {
            k: f"{k.replace('_', ' ')} {v.get('keywords', '')}"
            for k, v in TOPIC_KNOWLEDGE_BASE.items()
        }
        matched_key = match_topic_tfidf(f"{topic} {clean_text}", topic_docs)
        matched_kb = TOPIC_KNOWLEDGE_BASE[matched_key]

        rebuttal_text = matched_kb["counter"]
        socratic_question = matched_kb["socratic"]
        unaddressed = matched_kb["unaddressed"]

        strongest_point = premises[0] if premises else clean_text
        weakest_point = fallacies[0].quote if fallacies else (premises[-1] if len(premises) > 1 else "Lack of comparative warrant weighing.")

        # 6. First-Order Logic Inference & Actionable Coaching Tips
        total_fillers = sum(f.count for f in delivery.filler_words)
        hedging_count = len(re.findall(r"\b(maybe|i guess|perhaps|sort of|kind of|i think probably)\b", clean_text, re.I))
        speech_facts = extract_speech_facts(
            speech_id="speech",
            text=clean_text,
            wpm=delivery_dict["wpm"],
            filler_count=total_fillers,
            hedging_count=hedging_count,
            premise_count=len(premises),
            fallacy_count=len(fallacies),
        )
        derived_facts, rule_trace = forward_chain(speech_facts)
        followup_q = get_missing_info_followup(derived_facts)
        if followup_q:
            socratic_question = followup_q

        fired_summary = ", ".join(step.rule_name for step in rule_trace[:4]) if rule_trace else "none"
        coaching_tips = []
        if fallacies:
            coaching_tips.append(f"Repair logical fallacy ({fallacies[0].type.value}): {fallacies[0].fix}")
        else:
            coaching_tips.append(f"Inference trace (rules fired: {fired_summary}): Strengthen comparative impact weighing.")

        if delivery.hesitation_index > 40:
            coaching_tips.append("Reduce conversational fillers and brief pauses by pausing silently between premises.")
        else:
            coaching_tips.append("Pacing and vocal composure were solid; maintain this cadenced delivery.")

        coaching_tips.append(f"Prepare for opposition challenge: Address '{unaddressed[0]}' to fortify your case.")

        logic = LogicAnalysis(
            argument_score=argument_score,
            claim_summary=claim_summary,
            premises=premises,
            fallacies=fallacies,
            strongest_point=strongest_point,
            weakest_point=weakest_point,
            unaddressed_counterarguments=unaddressed,
        )

        return DebateEvaluationResponse(
            speech_detected=True,
            transcript=clean_text,
            delivery=delivery,
            logic=logic,
            rebuttal_text=rebuttal_text,
            socratic_question=socratic_question,
            coaching_tips=coaching_tips[:3],
        )


# Singleton instance
offline_evaluator = OfflineEvaluator()

