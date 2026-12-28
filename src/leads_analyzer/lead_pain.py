"""
Works out which pain to lead with, from scores the agents give each pain.

The agents judge and this does the sums, so the same scores always give the same
answer and no rule can be skipped.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from leads_analyzer.crews.pain_points_crew.pain_points_crew import (
    BuyerPainProfile,
    PainPoint,
    StrategicPainPoint,
)
from leads_analyzer.crews.pain_rating_crew.pain_rating_crew import (
    DeferredPain,
    PainPriorityMap,
    PainScores,
    PassedOverPain,
    RatedPain,
    ScoredPain,
)
from leads_analyzer.crews.service_matching_crew.service_matching_crew import (
    ServiceMatch,
    ServiceRecommendation,
)

# Hurting the buyer counts slightly more than how well we can help. Without real
# pain there is no urgency, however good the service.
BUYER_WEIGHT, OPPORTUNITY_WEIGHT = 0.55, 0.45
MIN_URGENCY = 7
MIN_FIT = 5
# A service at this score fixes a real part of the pain. That's enough to lead with only when the
# pain hurts them far more than the best one we can fix. Anything lower fixes something else.
PART_FIT = 4
FAR_MORE_IMPACT = 3.0
# The matching agents are told to cut anything below this, but they don't always do it.
MIN_MATCH = 4

PRODUCT_NAME = re.compile(r"^product_name:\s*(.+?)\s*$", re.MULTILINE)


def _key(service: str) -> str:
    return re.sub(r"[™®\s]+", " ", service).strip().casefold()


def _average(*scores: int) -> float:
    return round(sum(min(10, max(1, score)) for score in scores) / len(scores), 1)


def _services(names: Iterable[str], catalogue: str) -> list[str]:
    """Only real services, spelled as the catalogue spells them."""
    known = {_key(name): name for name in PRODUCT_NAME.findall(catalogue)}
    if not known:
        return [name for name in names if _key(name) not in ("", "none")]
    return list(dict.fromkeys(known[_key(name)] for name in names if _key(name) in known))


def _rate(pain: ScoredPain, catalogue: str) -> RatedPain:
    impact = _average(pain.severity, pain.urgency, pain.cost_of_inaction)
    opportunity = _average(pain.service_fit, pain.addressability, pain.competitive_advantage)
    return RatedPain(
        id=pain.id,
        pain=pain.pain,
        category=pain.category,
        buyer_impact_score=impact,
        service_opportunity_score=opportunity,
        priority_score=round(impact * BUYER_WEIGHT + opportunity * OPPORTUNITY_WEIGHT, 2),
        matching_services=_services(pain.matching_services, catalogue),
        urgency=pain.urgency,
        service_fit=pain.service_fit,
    )


def _short_of_fit(fit: int) -> str:
    said = f"Our best service scored {fit} out of 10 for fixing it"
    if fit < PART_FIT:
        return f"{said}, so it would fix something else."
    return f"{said}, so it has to hurt them far more than a problem we can fix fully."


def _far_bigger(pair: tuple[RatedPain, ScoredPain], lead: RatedPain) -> bool:
    """Whether a pain we can partly fix is so much bigger than the lead that it should lead."""
    rating, pain = pair
    return (
        bool(rating.matching_services)
        and PART_FIT <= pain.service_fit < MIN_FIT
        and pain.urgency >= MIN_URGENCY
        and pain.worth_opening_with
        and round(rating.buyer_impact_score - lead.buyer_impact_score, 1) >= FAR_MORE_IMPACT
    )


def promise_limit(pain: RatedPain) -> str:
    """What the offer and the email mustn't claim, when no service fixes this pain fully."""
    if pain.service_fit is None or pain.service_fit >= MIN_FIT:
        return ""
    if pain.service_fit < PART_FIT:
        return "our service doesn't fix this itself, so never promise that it does"
    return "our service fixes only part of this, so never promise to fix all of it"


def rank_pains(scores: PainScores, catalogue: str = "") -> PainPriorityMap:
    """
    The pain to lead with is the highest priority one that we have a service for, that the
    service really treats, that is urgent, and that would make the contact stop. If no pain
    meets all four, the last rules are dropped first. Fit comes before urgency, because an
    urgent pain we can't fix makes an email that offers the wrong thing.

    A pain our service only partly fixes takes the lead from one it fixes when it has the higher
    priority and hurts them far more. Otherwise a minor pain leads just because it's easy to fix.
    """
    if not scores.pains:
        raise ValueError("No pains were scored.")
    rated = [(_rate(pain, catalogue), pain) for pain in scores.pains]
    rated.sort(key=lambda pair: (-pair[0].priority_score, -pair[0].buyer_impact_score))

    def problems(pair: tuple[RatedPain, ScoredPain], rules: int) -> list[str]:
        rating, pain = pair
        checks = [
            (bool(rating.matching_services), "No service in the catalogue treats it."),
            (pain.service_fit >= MIN_FIT, _short_of_fit(pain.service_fit)),
            (
                pain.urgency >= MIN_URGENCY,
                f"Its urgency is {pain.urgency}, and a lead pain needs at least {MIN_URGENCY}.",
            ),
            (pain.worth_opening_with, "It’s too abstract to open a conversation with."),
        ]
        return [why for passed, why in checks[:rules] if not passed]

    for rules in (4, 3, 2, 1, 0):
        at = next((i for i, pair in enumerate(rated) if not problems(pair, rules)), None)
        if at is not None:
            break
    at = next((i for i in range(at) if _far_bigger(rated[i], rated[at][0])), at)
    lead, lead_scores = rated[at]
    return PainPriorityMap(
        ranked_pain_points=[rating for rating, _ in rated],
        lead_pain=lead,
        lead_pain_reasoning=lead_scores.opening_case,
        pains_to_defer=[
            DeferredPain(
                id=pain.id,
                pain=pain.pain,
                reason=pain.defer_reason,
                conversation_note=pain.conversation_note,
            )
            for rating, pain in rated
            if pain.defer_reason.strip() and rating is not lead
        ],
        passed_over=[
            PassedOverPain(id=pair[0].id, pain=pair[0].pain, reason=" ".join(problems(pair, rules)))
            for pair in rated[:at]
        ],
        strategic_note=scores.strategic_note,
        scores=scores.pains,
    )


PAIN_ID_RE = re.compile(r"\bpain_(\d+)\b", re.IGNORECASE)


def _pain_list(profile: Any) -> list[Any]:
    return [
        *(getattr(profile, "operational_pain_points", None) or []),
        *(getattr(profile, "strategic_pain_points", None) or []),
    ]


def assign_pain_ids(profile: BuyerPainProfile, *, keep_existing: bool = False) -> None:
    """
    Give each pain a stable id: pain_1, pain_2, … in operational-then-strategic order.
    A new Pains result always gets ids from code. A saved run keeps its ids only when
    every id is present and unique.
    """
    pains = _pain_list(profile)
    current = [str(getattr(pain, "id", "") or "").strip() for pain in pains]
    if keep_existing and current and all(current) and len(current) == len(set(current)):
        for pain, ident in zip(pains, current, strict=True):
            pain.id = ident
        return
    for index, pain in enumerate(pains, 1):
        pain.id = f"pain_{index}"


def _known_pains(source: Any) -> list[tuple[str, str]]:
    """(id, wording) from a pain profile or a ranking."""
    if source is None:
        return []
    if hasattr(source, "operational_pain_points") or hasattr(source, "strategic_pain_points"):
        return [
            (str(getattr(pain, "id", "") or ""), str(getattr(pain, "description", "") or ""))
            for pain in _pain_list(source)
        ]
    ranked = getattr(source, "ranked_pain_points", None)
    if ranked is not None:
        return [(str(getattr(pain, "id", "") or ""), str(getattr(pain, "pain", "") or "")) for pain in ranked]
    if isinstance(source, Mapping):
        if "operational_pain_points" in source or "strategic_pain_points" in source:
            items = [*(source.get("operational_pain_points") or []), *(source.get("strategic_pain_points") or [])]
            return [(str(item.get("id") or ""), str(item.get("description") or "")) for item in items]
        items = source.get("ranked_pain_points") or source.get("pains") or []
        return [(str(item.get("id") or ""), str(item.get("pain") or item.get("description") or "")) for item in items]
    return []


def _overlap(text: str, wording: str) -> int:
    return len(_words(text) & _words(wording))


def _assign_by_wording(items: Sequence[tuple[str, str]], known: Sequence[tuple[str, str]]) -> list[str]:
    """Match each (wording, model id) to a known pain. Wording first, one id per pain."""
    assigned = [""] * len(items)
    used_ids: set[str] = set()
    used_items: set[int] = set()
    pairs: list[tuple[int, int, int, str]] = []
    for index, (text, given) in enumerate(items):
        for pain_id, wording in known:
            if not pain_id:
                continue
            score = _overlap(text, wording)
            if score:
                pairs.append((score, int(given == pain_id), index, pain_id))
    pairs.sort(key=lambda row: (row[0], row[1]), reverse=True)
    for _score, _agree, index, pain_id in pairs:
        if index in used_items or pain_id in used_ids:
            continue
        assigned[index] = pain_id
        used_items.add(index)
        used_ids.add(pain_id)
    known_ids = {pain_id for pain_id, _ in known if pain_id}
    for index, (_text, given) in enumerate(items):
        if assigned[index]:
            continue
        if given and given in known_ids and given not in used_ids:
            assigned[index] = given
            used_ids.add(given)
    return assigned


def _id_from_ranked(text: str, ranked: Sequence[Any]) -> str:
    """Take the id of the ranked pain with the same wording. Do not consume that id."""
    exact = next(
        (
            item
            for item in ranked
            if str(getattr(item, "pain", "") or "") == text and str(getattr(item, "id", "") or "")
        ),
        None,
    )
    if exact is not None:
        return str(exact.id)
    best = 0
    found = ""
    for item in ranked:
        pain_id = str(getattr(item, "id", "") or "")
        score = _overlap(text, str(getattr(item, "pain", "") or ""))
        if pain_id and score > best:
            best = score
            found = pain_id
    return found if best else ""


def _id_for(text: str, known: Sequence[tuple[str, str]], given: str = "") -> str:
    """Match one service line to a pain. Wording wins; the model id only settles a tie or a miss."""
    best = 0
    ties: list[str] = []
    for pain_id, wording in known:
        if not pain_id:
            continue
        score = _overlap(text, wording)
        if score > best:
            best = score
            ties = [pain_id]
        elif score and score == best:
            ties.append(pain_id)
    if best:
        return given if given in ties else ties[0]
    if given and any(given == item[0] for item in known):
        return given
    return ""


def carry_pain_ids(target: Any, source: Any) -> None:
    """Copy pain ids onto rank scores, a ranking, or a service match. Wording is matched first."""
    known = _known_pains(source)
    if not known or target is None:
        return

    def apply(items: Sequence[Any], text_attr: str, id_attr: str) -> None:
        pairs = [
            (str(getattr(item, text_attr, "") or ""), str(getattr(item, id_attr, "") or ""))
            for item in items
        ]
        for item, ident in zip(items, _assign_by_wording(pairs, known), strict=True):
            setattr(item, id_attr, ident)

    if hasattr(target, "pains"):
        apply(target.pains, "pain", "id")
        return
    if hasattr(target, "ranked_pain_points"):
        apply(target.ranked_pain_points, "pain", "id")
        ranked = target.ranked_pain_points
        if getattr(target, "lead_pain", None) is not None:
            target.lead_pain.id = _id_from_ranked(str(target.lead_pain.pain or ""), ranked)
        for item in getattr(target, "pains_to_defer", None) or []:
            item.id = _id_from_ranked(str(item.pain or ""), ranked)
        for item in getattr(target, "passed_over", None) or []:
            item.id = _id_from_ranked(str(item.pain or ""), ranked)
        return
    if hasattr(target, "headline_service"):
        headline = target.headline_service
        headline.pain_id = _id_for(str(headline.pain_addressed or ""), known, str(headline.pain_id or ""))
        for item in getattr(target, "shortlist", None) or []:
            item.pain_id = _id_for(str(item.pain_addressed or ""), known, str(item.pain_id or ""))


def merge_repeated_pains(profile: BuyerPainProfile) -> None:
    """
    Two agents look for pains, and they often find the same one and word it differently. The
    first is kept, because the operational agent names the thing that breaks.

    In six real runs, repeats shared at least 60% of their words and different pains at most 40%.
    """
    kept: list[PainPoint | StrategicPainPoint] = []
    for pain in [*profile.operational_pain_points, *profile.strategic_pain_points]:
        words = _words(pain.description)
        for other in kept:
            theirs = _words(other.description)
            shared = len(words & theirs)
            if shared >= 5 and shared >= min(len(words), len(theirs)) / 2:
                _merge(other, pain)
                break
        else:
            kept.append(pain)
    profile.operational_pain_points = [p for p in kept if isinstance(p, PainPoint)]
    profile.strategic_pain_points = [p for p in kept if isinstance(p, StrategicPainPoint)]


def _merge(kept: PainPoint | StrategicPainPoint, repeat: PainPoint | StrategicPainPoint) -> None:
    levels = ["low", "medium", "high"]
    kept.urgency = max(
        kept.urgency, repeat.urgency, key=lambda u: levels.index(u.lower()) if u.lower() in levels else -1
    )
    seen = [p.evidence_type.strip().lower() == "observed" for p in (kept, repeat)]
    if seen == [False, True]:
        # What was seen is what the description must say, so the evidence and wording move together.
        kept.description = repeat.description
        kept.evidence_type, kept.source_signal = repeat.evidence_type, repeat.source_signal


def _words(text: str) -> set[str]:
    return {word[:6] for word in re.findall(r"[^\W\d_]{4,}", text.lower())}


def _closest(text: str, pains: Sequence[RatedPain]) -> RatedPain:
    """Prefer a stable pain id when the text carries one. Otherwise compare words."""
    if match := PAIN_ID_RE.search(text or ""):
        found = f"pain_{match.group(1)}"
        named = next((pain for pain in pains if pain.id == found), None)
        if named:
            return named
    words = _words(text)
    return max(pains, key=lambda p: (len(words & _words(p.pain)), p.priority_score))


def choose_service(
    service: str, rank: Mapping[str, Any], match: Mapping[str, Any]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """
    The rank and match results as they'd be had the engine led with `service`, which must
    be on the shortlist. The pain that service treats becomes the lead pain.
    """
    ranking = PainPriorityMap.model_validate(rank)
    advice = ServiceRecommendation.model_validate(match)
    before = advice.headline_service
    if _key(service) == _key(before.service_name):
        raise ValueError(f"{before.service_name} already leads.")
    chosen = next((s for s in advice.shortlist if _key(s.service_name) == _key(service)), None)
    if chosen is None:
        raise ValueError(f"{service} isn't on the shortlist.")

    pains = ranking.ranked_pain_points
    treated = [p for p in pains if _key(service) in map(_key, p.matching_services)]
    lead = _closest(chosen.pain_addressed, treated or pains)
    ranking.lead_pain = lead
    ranking.lead_pain_reasoning = chosen.rationale
    ranking.pains_to_defer = [
        p for p in ranking.pains_to_defer if _closest(p.pain, pains) is not lead
    ]
    ranking.passed_over = []

    _promote(advice, chosen, f"Chosen by the sender over {before.service_name}.")
    return {**ranking.model_dump(), "chosen": True}, {**advice.model_dump(), "chosen": True}


def _promote(advice: ServiceRecommendation, service: ServiceMatch, reason: str) -> None:
    """Puts a shortlisted service first. The old pitch and reasons were for the other one."""
    before, keys = advice.headline_service, {_key(service.service_name)}
    keys.add(_key(before.service_name))
    advice.headline_service = service
    advice.shortlist = [before, *(s for s in advice.shortlist if _key(s.service_name) not in keys)]
    advice.lead_with_pitch = f"{service.service_name} for this problem: {service.pain_addressed} {service.rationale}"
    advice.recommendation_reasoning = f"{reason} {service.rationale}"
    advice.services_to_avoid = [
        s for s in advice.services_to_avoid if _key(service.service_name) not in _key(s)
    ]


def _is_match(service: ServiceMatch) -> bool:
    return min(service.fit_score, service.impact_score) >= MIN_MATCH


def _drop_contradictions(advice: ServiceRecommendation) -> None:
    """A service can't be both on the shortlist and one to avoid. Its scores put it on the shortlist."""
    offered = {_key(s.service_name) for s in [advice.headline_service, *advice.shortlist]}
    advice.services_to_avoid = [
        item for item in advice.services_to_avoid if not any(name in _key(item) for name in offered)
    ]


def align(ranking: PainPriorityMap, advice: ServiceRecommendation) -> bool:
    """
    Makes sure the service leading the email treats the pain leading it, and says whether
    the lead pain had to change. An email built on two different problems reads as one
    about neither.

    The service gives way first, because the pain was picked by rule. Only when nothing on
    the shortlist treats that pain does the pain give way. A service that scored too low to
    be recommended gives way too, as long as a better one was shortlisted.
    """
    lead, headline = ranking.lead_pain, advice.headline_service
    treats = set(map(_key, lead.matching_services))
    good = [s for s in advice.shortlist if _is_match(s)]
    weak = bool(good) and not _is_match(headline)
    if good:
        advice.shortlist = [s for s in advice.shortlist if _is_match(s) or s == headline]
    _drop_contradictions(advice)
    if _key(headline.service_name) in treats and not weak:
        return False
    fitting = [s for s in good or advice.shortlist if _key(s.service_name) in treats]
    if fitting or weak:
        best = max(fitting or good, key=lambda s: s.fit_score + s.impact_score)
        reason = (
            f"it scored only {headline.fit_score} for fit and {headline.impact_score} for impact."
            if weak
            else "it treats a different pain."
        )
        _promote(advice, best, f"{headline.service_name} was suggested, but {reason}")
        if weak:
            advice.shortlist = [s for s in advice.shortlist if _is_match(s)]
        if fitting:
            return False
        headline = best

    pains = ranking.ranked_pain_points
    treated = [p for p in pains if _key(headline.service_name) in map(_key, p.matching_services)]
    new = _closest(headline.pain_addressed, treated or pains)
    if new.pain == lead.pain:
        return False
    ranking.lead_pain = new
    ranking.lead_pain_reasoning = headline.rationale
    ranking.passed_over = [
        *(p for p in ranking.passed_over if p.pain != new.pain),
        PassedOverPain(id=lead.id, pain=lead.pain, reason="No service that treats it made the shortlist."),
    ]
    ranking.pains_to_defer = [p for p in ranking.pains_to_defer if _closest(p.pain, pains) is not new]
    return True
