"""Phase 2 First-Order Logic Knowledge Base, Inference Engine, Intent Recognizer, and Explainer.

Implements:
1. Intent recognition (keyword + regex patterns)
2. Knowledge base of facts and 20 first-order logic rules with variables (?x)
3. Inference engine: unify(), forward_chain(), backward_chain()
4. Dialogue & explanation: "Why?" rule traces and missing-info follow-up questions
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import math
import re
from typing import Any, Dict, List, Optional, Set, Tuple

Term = Any
Atom = Tuple[Any, ...]
Substitution = Dict[str, Any]


@dataclass(frozen=True)
class Rule:
    """First-order Horn clause: body[0] AND body[1] ... => head."""

    name: str
    head: Atom
    body: Tuple[Atom, ...]
    description: str


@dataclass(frozen=True)
class TraceStep:
    """Records a single rule firing with its variable substitution."""

    rule_name: str
    conclusion: Atom
    bindings: Substitution
    description: str


# Built-in comparison predicates evaluated directly during unification/chaining
COMPARISON_OPS = {
    "ge": lambda a, b: isinstance(a, (int, float)) and isinstance(b, (int, float)) and a >= b,
    "le": lambda a, b: isinstance(a, (int, float)) and isinstance(b, (int, float)) and a <= b,
    "gt": lambda a, b: isinstance(a, (int, float)) and isinstance(b, (int, float)) and a > b,
    "lt": lambda a, b: isinstance(a, (int, float)) and isinstance(b, (int, float)) and a < b,
    "eq": lambda a, b: a == b,
    "ne": lambda a, b: a != b,
}


def is_variable(term: Any) -> bool:
    """Variables are strings prefixed with '?' (e.g. '?s', '?w')."""
    return isinstance(term, str) and term.startswith("?")


def substitute(atom: Atom, theta: Substitution) -> Atom:
    """Applies variable bindings in theta to an atom."""
    return tuple(theta.get(t, t) if is_variable(t) else t for t in atom)


def unify(x: Any, y: Any, theta: Optional[Substitution] = None) -> Optional[Substitution]:
    """Unifies two terms or atoms under substitution theta; returns None on failure."""
    if theta is None:
        theta = {}
    else:
        theta = dict(theta)

    if x == y:
        return theta
    if is_variable(x):
        return _unify_var(x, y, theta)
    if is_variable(y):
        return _unify_var(y, x, theta)
    if isinstance(x, (tuple, list)) and isinstance(y, (tuple, list)):
        if len(x) != len(y):
            return None
        for xi, yi in zip(x, y):
            theta = unify(xi, yi, theta)
            if theta is None:
                return None
        return theta
    return None


def _unify_var(var: str, x: Any, theta: Substitution) -> Optional[Substitution]:
    if var in theta:
        return unify(theta[var], x, theta)
    if is_variable(x) and x in theta:
        return unify(var, theta[x], theta)
    theta[var] = x
    return theta


def _eval_builtin(atom: Atom, theta: Substitution) -> bool:
    """Evaluates built-in comparison predicates like ('ge', '?w', 120)."""
    resolved = substitute(atom, theta)
    pred = resolved[0]
    if pred not in COMPARISON_OPS or len(resolved) != 3:
        return False
    a, b = resolved[1], resolved[2]
    if is_variable(a) or is_variable(b):
        return False
    return COMPARISON_OPS[pred](a, b)


# ---------------------------------------------------------------------------
# Parliamentary Debate Domain Knowledge Base (20 First-Order Logic Rules)
# ---------------------------------------------------------------------------
DEBATE_RULES: List[Rule] = [
    Rule(
        name="R1",
        head=("pacing_too_slow", "?s"),
        body=(("wpm", "?s", "?w"), ("lt", "?w", 105)),
        description="Speaking rate below 105 WPM is too slow for parliamentary debate.",
    ),
    Rule(
        name="R2",
        head=("pacing_too_fast", "?s"),
        body=(("wpm", "?s", "?w"), ("gt", "?w", 185)),
        description="Speaking rate above 185 WPM risks losing adjudicator comprehension.",
    ),
    Rule(
        name="R3",
        head=("pacing_ok", "?s"),
        body=(("wpm", "?s", "?w"), ("ge", "?w", 105), ("le", "?w", 185)),
        description="Speaking rate between 105 and 185 WPM is well-paced.",
    ),
    Rule(
        name="R4",
        head=("low_fillers", "?s"),
        body=(("filler_count", "?s", "?f"), ("le", "?f", 2)),
        description="Two or fewer verbal fillers indicates crisp vocal delivery.",
    ),
    Rule(
        name="R5",
        head=("high_fillers", "?s"),
        body=(("filler_count", "?s", "?f"), ("gt", "?f", 2)),
        description="More than two verbal fillers increases perceived hesitation.",
    ),
    Rule(
        name="R6",
        head=("low_hedging", "?s"),
        body=(("hedging_count", "?s", "?h"), ("le", "?h", 1)),
        description="At most one hedging phrase preserves assertive speaker ethos.",
    ),
    Rule(
        name="R7",
        head=("high_hedging", "?s"),
        body=(("hedging_count", "?s", "?h"), ("gt", "?h", 1)),
        description="Frequent hedging phrases ('maybe', 'I guess') weaken assertiveness.",
    ),
    Rule(
        name="R8",
        head=("delivery_strong", "?s"),
        body=(("pacing_ok", "?s"), ("low_fillers", "?s"), ("low_hedging", "?s")),
        description="Strong delivery requires steady pacing, low fillers, and low hedging.",
    ),
    Rule(
        name="R9",
        head=("delivery_needs_work", "?s"),
        body=(("high_fillers", "?s"),),
        description="Delivery needs work when verbal fillers are high.",
    ),
    Rule(
        name="R10",
        head=("delivery_needs_work", "?s"),
        body=(("high_hedging", "?s"),),
        description="Delivery needs work when hedging language undermines confidence.",
    ),
    Rule(
        name="R11",
        head=("has_substance", "?s"),
        body=(("word_count", "?s", "?n"), ("ge", "?n", 20)),
        description="At least 20 words provides enough substance for an opening/rebuttal claim.",
    ),
    Rule(
        name="R12",
        head=("too_brief", "?s"),
        body=(("word_count", "?s", "?n"), ("lt", "?n", 20)),
        description="Fewer than 20 words is too brief to develop a complete argument.",
    ),
    Rule(
        name="R13",
        head=("well_structured", "?s"),
        body=(("premise_count", "?s", "?p"), ("ge", "?p", 2)),
        description="Two or more distinct premises establish structured argumentation.",
    ),
    Rule(
        name="R14",
        head=("logic_flawed", "?s"),
        body=(("fallacy_count", "?s", "?c"), ("gt", "?c", 0)),
        description="One or more detected logical fallacies weakens logical soundness.",
    ),
    Rule(
        name="R15",
        head=("logic_clean", "?s"),
        body=(("fallacy_count", "?s", "?c"), ("eq", "?c", 0)),
        description="Zero detected logical fallacies preserves logical integrity.",
    ),
    Rule(
        name="R16",
        head=("needs_warrant", "?s"),
        body=(("has_warrant", "?s", False),),
        description="A claim without causal/comparative warrant ('because', 'therefore', 'evidence') is unverified.",
    ),
    Rule(
        name="R17",
        head=("case_persuasive", "?s"),
        body=(
            ("has_substance", "?s"),
            ("well_structured", "?s"),
            ("logic_clean", "?s"),
            ("has_warrant", "?s", True),
        ),
        description="A persuasive case combines substance, multiple premises, clean logic, and an explicit warrant.",
    ),
    Rule(
        name="R18",
        head=("round_competitive", "?s"),
        body=(("delivery_strong", "?s"), ("case_persuasive", "?s")),
        description="A speech is tournament-competitive when both delivery and case persuasion hold.",
    ),
    Rule(
        name="R19",
        head=("needs_followup", "?s"),
        body=(("too_brief", "?s"),),
        description="Follow-up clarification is needed when the speech is too brief.",
    ),
    Rule(
        name="R20",
        head=("needs_followup", "?s"),
        body=(("needs_warrant", "?s"),),
        description="Follow-up evidence question is needed when no causal warrant is stated.",
    ),
    Rule(
        name="R21",
        head=("empirical_warrant", "?s"),
        body=(("has_empirical", "?s", True),),
        description="Argument cites empirical evidence, data, statistics, or studies.",
    ),
    Rule(
        name="R22",
        head=("comparative_weighing", "?s"),
        body=(("has_comparative", "?s", True),),
        description="Argument weighs impacts comparatively ('outweighs', 'more than', 'even if').",
    ),
    Rule(
        name="R23",
        head=("impact_grounded", "?s"),
        body=(("has_stakeholder", "?s", True),),
        description="Argument identifies concrete stakeholders affected by the motion.",
    ),
    Rule(
        name="R24",
        head=("rebuttal_engaged", "?s"),
        body=(("addresses_counter", "?s", True),),
        description="Argument pre-empts or engages opposing viewpoints ('however', 'although').",
    ),
    Rule(
        name="R25",
        head=("strong_burden_proof", "?s"),
        body=(("empirical_warrant", "?s"), ("impact_grounded", "?s"), ("has_warrant", "?s", True)),
        description="Burden of proof is strongly met with causal warrant, empirical backing, and stakeholder impact.",
    ),
    Rule(
        name="R26",
        head=("missing_empirical", "?s"),
        body=(("has_substance", "?s"), ("has_empirical", "?s", False)),
        description="Substantive claim lacks empirical data, precedent, or measurable metrics.",
    ),
    Rule(
        name="R27",
        head=("missing_comparative", "?s"),
        body=(("has_substance", "?s"), ("has_comparative", "?s", False)),
        description="Substantive claim lacks comparative impact weighing against the opposing case.",
    ),
]


def _match_body(
    body: Tuple[Atom, ...],
    facts: Set[Atom],
    theta: Substitution,
) -> List[Substitution]:
    """Finds all substitutions extending theta that satisfy every atom in body."""
    if not body:
        return [theta]

    first, rest = body[0], body[1:]
    pred = first[0]

    if pred in COMPARISON_OPS:
        if _eval_builtin(first, theta):
            return _match_body(rest, facts, theta)
        return []

    results: List[Substitution] = []
    for fact in facts:
        if fact[0] != pred:
            continue
        new_theta = unify(first, fact, theta)
        if new_theta is not None:
            results.extend(_match_body(rest, facts, new_theta))
    return results


def forward_chain(
    initial_facts: List[Atom],
    rules: List[Rule] = DEBATE_RULES,
) -> Tuple[Set[Atom], List[TraceStep]]:
    """Derives all reachable facts bottom-up and records the rule trace."""
    known: Set[Atom] = set(initial_facts)
    trace: List[TraceStep] = []

    changed = True
    while changed:
        changed = False
        for rule in rules:
            for bindings in _match_body(rule.body, known, {}):
                inferred = substitute(rule.head, bindings)
                if inferred not in known:
                    known.add(inferred)
                    trace.append(
                        TraceStep(
                            rule_name=rule.name,
                            conclusion=inferred,
                            bindings=bindings,
                            description=rule.description,
                        )
                    )
                    changed = True

    return known, trace


def backward_chain(
    goal: Atom,
    facts: Set[Atom],
    rules: List[Rule] = DEBATE_RULES,
    theta: Optional[Substitution] = None,
    visited: Optional[Set[Atom]] = None,
) -> Tuple[bool, Optional[Substitution], List[str]]:
    """Proves goal top-down from facts and rules, returning (proved, bindings, proof_lines)."""
    if theta is None:
        theta = {}
    if visited is None:
        visited = set()

    resolved_goal = substitute(goal, theta)
    if resolved_goal in visited:
        return False, None, []

    # 1. Built-in comparison predicate
    if resolved_goal[0] in COMPARISON_OPS:
        ok = _eval_builtin(resolved_goal, theta)
        status = "YES" if ok else "NO"
        return ok, (theta if ok else None), [f"Check {resolved_goal} -> {status}"]

    # 2. Direct fact lookup
    for fact in facts:
        unified = unify(resolved_goal, fact, theta)
        if unified is not None:
            return True, unified, [f"Fact {fact} -> YES (bindings={unified})"]

    # 3. Try rules whose head unifies with the goal
    next_visited = visited | {resolved_goal}
    for rule in rules:
        head_bindings = unify(rule.head, resolved_goal, theta)
        if head_bindings is None:
            continue

        all_subgoals_ok = True
        curr_theta = head_bindings
        sub_lines: List[str] = []

        for subgoal in rule.body:
            ok, new_theta, lines = backward_chain(
                subgoal, facts, rules, curr_theta, next_visited
            )
            sub_lines.extend(f"  {line}" for line in lines)
            if not ok or new_theta is None:
                all_subgoals_ok = False
                break
            curr_theta = new_theta

        header = f"Goal {resolved_goal} via {rule.name} ({rule.description})"
        if all_subgoals_ok:
            return True, curr_theta, [header, *sub_lines, f"  -> PROVED {substitute(goal, curr_theta)}"]

    return False, None, [f"Goal {resolved_goal} -> NOT PROVED"]


# ---------------------------------------------------------------------------
# Intent Recognition (Module 1: Keywords + Regex)
# ---------------------------------------------------------------------------
INTENT_PATTERNS: List[Tuple[str, re.Pattern[str]]] = [
    ("ask_why", re.compile(r"^\s*(why|explain)\b|\b(why did you|how did you|explain your|show rules|rule trace|justify your)\b", re.I)),
    ("ask_fallacy", re.compile(r"\b(fallac(y|ies)|flaw|fix|repair|flagged|logical)\b", re.I)),
    ("ask_delivery", re.compile(r"\b(pace|pacing|wpm|filler|hesitat|confiden|delivery|speed|um|uh)\b", re.I)),
    ("ask_rebuttal", re.compile(r"\b(rebut|counter|opponent|poi|clash|response)\b", re.I)),
    ("ask_evidence", re.compile(r"\b(evidence|warrant|proof|example|criteria|data|support)\b", re.I)),
    ("greeting", re.compile(r"^\s*(hi|hello|hey|yo|greetings|good morning|good evening)\b", re.I)),
]


def recognize_intent(query: str) -> str:
    """Classifies a user message into a debate coaching intent."""
    text = (query or "").strip()
    if not text:
        return "general_debate"
    for intent, pattern in INTENT_PATTERNS:
        if pattern.search(text):
            return intent
    return "general_debate"


# ---------------------------------------------------------------------------
# Fact Extraction + "Why?" Explanation + Missing-Info Follow-ups
# ---------------------------------------------------------------------------
WARRANT_PATTERN = re.compile(
    r"\b(because|since|therefore|thus|consequently|evidence|studies|data|shows that|proves|leads to|results in)\b",
    re.I,
)
EMPIRICAL_PATTERN = re.compile(
    r"\b(\d+%?|percent|study|studies|data|research|statistics|stats|report|survey|empirical|evidence|oecd|gdp)\b",
    re.I,
)
COMPARATIVE_PATTERN = re.compile(
    r"\b(outweigh|outweighs|more than|less than|worse than|better than|compared to|even if|rather than|net)\b",
    re.I,
)
STAKEHOLDER_PATTERN = re.compile(
    r"\b(workers?|students?|consumers?|patients?|citizens?|communities|families|poor|vulnerable|society|economy|businesses|employees)\b",
    re.I,
)
COUNTER_PATTERN = re.compile(
    r"\b(although|even though|however|critics|opponents|concede|while it is true|despite)\b",
    re.I,
)


def extract_speech_facts(
    *,
    speech_id: str = "speech",
    text: str,
    wpm: int,
    filler_count: int,
    hedging_count: int,
    premise_count: int,
    fallacy_count: int,
) -> List[Atom]:
    """Converts measured speech attributes into FOL facts for the knowledge base."""
    raw = text or ""
    words = re.findall(r"\b[a-zA-Z']+\b", raw)
    has_warrant = bool(WARRANT_PATTERN.search(raw))
    return [
        ("wpm", speech_id, int(wpm)),
        ("filler_count", speech_id, int(filler_count)),
        ("hedging_count", speech_id, int(hedging_count)),
        ("word_count", speech_id, len(words)),
        ("premise_count", speech_id, int(premise_count)),
        ("fallacy_count", speech_id, int(fallacy_count)),
        ("has_warrant", speech_id, has_warrant),
        ("has_empirical", speech_id, bool(EMPIRICAL_PATTERN.search(raw))),
        ("has_comparative", speech_id, bool(COMPARATIVE_PATTERN.search(raw))),
        ("has_stakeholder", speech_id, bool(STAKEHOLDER_PATTERN.search(raw))),
        ("addresses_counter", speech_id, bool(COUNTER_PATTERN.search(raw))),
    ]


def build_why_explanation(trace: List[TraceStep], facts: Set[Atom], speech_id: str = "speech") -> str:
    """Formats a concise human-readable 'Why?' trace from fired rules and backward chaining."""
    if not trace:
        return "No inference rules fired because no speech facts were provided."

    lines = ["Rule-Based Inference Trace:"]
    for step in trace:
        bindings_str = ", ".join(f"{k}={v}" for k, v in step.bindings.items()) or "none"
        lines.append(f"- {step.rule_name} -> {step.conclusion} (bindings: {bindings_str}): {step.description}")

    proved, _, proof_lines = backward_chain(("round_competitive", speech_id), facts)
    lines.append("")
    lines.append(f"Backward Chaining Check (round_competitive({speech_id})): {'PROVED' if proved else 'NOT PROVED'}")
    for pl in proof_lines[:6]:
        lines.append(f"  {pl}")
    return "\n".join(lines)


def get_missing_info_followup(derived_facts: Set[Atom], speech_id: str = "speech") -> Optional[str]:
    """Returns a follow-up question if the inference engine derived needs_followup."""
    if ("too_brief", speech_id) in derived_facts:
        return "Your speech was under 20 words. What is your central claim and at least one supporting premise?"
    if ("needs_warrant", speech_id) in derived_facts:
        return "I couldn't detect an explicit causal warrant ('because', 'therefore', 'evidence'). What evidence or mechanism proves your claim?"
    return None


def _tokenize_tfidf(text: str) -> List[str]:
    return re.findall(r"[a-z]{2,}", (text or "").lower())


def match_topic_tfidf(
    query: str,
    topic_docs: Dict[str, str],
    fallback: str = "general",
    min_score: float = 0.02,
) -> str:
    """Matches a query to the closest topic key using TF-IDF and cosine similarity."""
    query_tokens = _tokenize_tfidf(query)
    if not query_tokens or not topic_docs:
        return fallback

    docs_tokens: Dict[str, List[str]] = {
        key: _tokenize_tfidf(doc) for key, doc in topic_docs.items() if key != fallback
    }
    if not docs_tokens:
        return fallback

    n_docs = len(docs_tokens) + 1  # include query for smooth IDF
    df: Counter[str] = Counter(set(query_tokens))
    for tokens in docs_tokens.values():
        df.update(set(tokens))

    def _tfidf_vec(tokens: List[str]) -> Dict[str, float]:
        tf = Counter(tokens)
        total = max(len(tokens), 1)
        return {
            term: (count / total) * (math.log((n_docs + 1) / (df[term] + 1)) + 1.0)
            for term, count in tf.items()
        }

    q_vec = _tfidf_vec(query_tokens)
    q_norm = math.sqrt(sum(v * v for v in q_vec.values()))
    if q_norm == 0:
        return fallback

    best_key = fallback
    best_score = min_score
    for key, tokens in docs_tokens.items():
        d_vec = _tfidf_vec(tokens)
        d_norm = math.sqrt(sum(v * v for v in d_vec.values()))
        if d_norm == 0:
            continue
        dot = sum(q_vec[t] * d_vec[t] for t in q_vec if t in d_vec)
        sim = dot / (q_norm * d_norm)
        if sim > best_score:
            best_score = sim
            best_key = key

    return best_key
