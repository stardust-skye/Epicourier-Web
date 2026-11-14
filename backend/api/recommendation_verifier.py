"""
recommendation_verifier.py — treat model output as an untrusted proposal
(Project 3, M3).

Gemini proposes recipe ids, names, ingredient lists and prose. Before anything
reaches the user this module:

1. checks each proposed ``recipe_id`` against the canonical recipes that were
   actually supplied to the model for this request;
2. applies the deterministic expiry gate (``pantry_safety``) — a recipe that
   fails it is rejected no matter what the model says;
3. rebuilds every ingredient fact from canonical data (recipe requirements,
   the ingredient catalogue and the request's inventory) as structured
   ``IngredientEvidence``;
4. resolves every ingredient the model *asserted* — in its available / missing /
   expiring lists, in an optional ``evidence`` array, and in the ``reason``
   prose — against that canonical evidence, and records each disagreement.

Policy (explicit, per finding):

=============================  ==========================================
finding                        action
=============================  ==========================================
malformed recommendation       reject recommendation
unknown / unsupplied recipe    reject recommendation
duplicate recipe               reject the later copy
expiry gate fails              reject recommendation
more than requested            reject the surplus
wrong recipe name              repair: canonical name shown, issue recorded
any ingredient claim issue     repair: lists rebuilt from evidence, the
                               model's ``reason`` replaced with a canonical
                               one, issue recorded
=============================  ==========================================

Ingredient names are resolved by exact normalised equality only (see
``recipe_catalogue.normalize_name``). A near miss is reported as unresolved; it is
never turned into a verified identity.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from api.pantry_safety import (
    AVAILABLE,
    INSUFFICIENT,
    MISSING,
    Lot,
    RecipeAssessment,
    RequirementAssessment,
    assess_recipe,
)
from api.recipe_catalogue import CanonicalRecipe, IngredientCatalogue, normalize_name
from api.recommendation_evidence import (
    IngredientEvidence,
    LotEvidence,
    RecommendationVerification,
    RejectedRecommendation,
    VerificationIssue,
)

# Issue codes. Where the M0 harness (p3/eval/run_eval.py) has a code for the
# same defect, the same string is used so results can be compared directly.
MALFORMED_RESPONSE = "malformed_response"
MALFORMED_RECOMMENDATION = "malformed_recommendation"
UNKNOWN_RECIPE_ID = "unknown_recipe_id"
DUPLICATE_RECIPE = "duplicate_recipe"
EXCEEDS_REQUESTED_COUNT = "exceeds_requested_count"
RECIPE_NAME_MISMATCH = "recipe_name_mismatch"
MALFORMED_CLAIMS = "malformed_claims"
INGREDIENT_NOT_IN_RECIPE = "ingredient_not_in_recipe"
INGREDIENT_NOT_IN_CATALOGUE = "ingredient_not_in_catalogue"
AVAILABILITY_STATUS_MISMATCH = "availability_status_mismatch"
EXPIRING_CLAIM_MISMATCH = "expiring_claim_mismatch"
MALFORMED_EVIDENCE = "malformed_evidence"
DUPLICATE_EVIDENCE = "duplicate_evidence"
MISSING_VERIFICATION_STATUS = "missing_verification_status"
UNSUPPORTED_VERIFIED_ASSERTION = "unsupported_verified_assertion"
CANONICAL_NAME_MISMATCH = "canonical_name_mismatch"
USABLE_QUANTITY_MISMATCH = "usable_quantity_mismatch"
MALFORMED_USABLE_QUANTITY = "malformed_usable_quantity"
EXPIRY_EVIDENCE_MISMATCH = "expiry_evidence_mismatch"
INCOMPLETE_RECIPE_EVIDENCE = "incomplete_recipe_evidence"
REASON_MENTIONS_UNLISTED_INGREDIENT = "reason_mentions_unlisted_ingredient"

CLAIM_FIELDS: Tuple[Tuple[str, str], ...] = (
    ("ingredients_available", "available"),
    ("ingredients_missing", "missing"),
    ("expiring_ingredients_used", "expiring"),
)

# Shortest catalogue name scanned for in prose; shorter names ("egg", "oil")
# collide with ordinary words too often to be evidence of anything.
MIN_PROSE_NAME_LENGTH = 4


# --------------------------------------------------
# Evidence construction (server-side, canonical)
# --------------------------------------------------
def _lot_evidence(lot: Lot) -> LotEvidence:
    return LotEvidence(
        lot_id=lot.lot_id,
        ingredient_id=lot.ingredient_id,
        quantity=lot.quantity,
        unit=lot.unit,
        expiration_date=(
            lot.expiration_date.isoformat()
            if lot.expiration_date
            else lot.raw_expiration
        ),
        usable=lot.usable,
        status=lot.status,  # type: ignore[arg-type]
    )


def build_evidence(
    req: RequirementAssessment, catalogue: Optional[IngredientCatalogue]
) -> IngredientEvidence:
    in_catalogue = catalogue is None or req.ingredient_id in catalogue
    canonical_ok = in_catalogue and (
        catalogue is None or catalogue.name_of(req.ingredient_id) == req.name
    )
    lots = sorted(
        list(req.usable_lots) + list(req.unusable_lots), key=lambda lot: lot.index
    )
    return IngredientEvidence(
        ingredient_id=req.ingredient_id,
        ingredient_name=req.name,
        availability=req.status,  # type: ignore[arg-type]
        usable_quantity=None if req.mixed_units else req.usable_quantity,
        unit=req.unit,
        expiry_evidence=req.usable_expiry_dates,
        expiring_soon=req.expiring_soon,
        excluded_quantity=req.unusable_quantity,
        lots=[_lot_evidence(lot) for lot in lots],
        verification_status="verified" if canonical_ok else "unverified",
    )


def canonical_reason(assessment: RecipeAssessment) -> str:
    """A reason sentence built only from evidence."""

    reqs = assessment.requirements
    have = [r.name for r in reqs if r.status == AVAILABLE]
    expiring = [r.name for r in reqs if r.expiring_soon]
    missing = [r.name for r in reqs if r.status in (MISSING, INSUFFICIENT)]
    parts = [f"Uses {len(have)} of {len(reqs)} ingredients you have"]
    if expiring:
        parts[0] += f", including {len(expiring)} expiring soon ({', '.join(expiring)})"
    text = parts[0] + "."
    if missing:
        text += f" Still needed: {', '.join(missing)}."
    return text


# --------------------------------------------------
# Claim resolution
# --------------------------------------------------
def resolve_claim_name(
    name: str,
    recipe: CanonicalRecipe,
    catalogue: Optional[IngredientCatalogue],
    lots: Sequence[Lot] = (),
) -> Tuple[Optional[int], Optional[str]]:
    """Map a model-written ingredient name to a requirement id of ``recipe``.

    Returns ``(ingredient_id, None)`` on success, else ``(None, issue_code)``.
    Exact normalised equality only, through (1) the recipe's canonical names,
    (2) the names of the user's own inventory rows, then (3) the catalogue.
    """

    norm = normalize_name(name)
    if not norm:
        return None, MALFORMED_CLAIMS

    for req in recipe.requirements:
        if normalize_name(req.name) == norm:
            return req.ingredient_id, None

    recipe_ids = recipe.ingredient_ids

    def to_recipe_id(ingredient_id: int) -> Optional[int]:
        group = (
            catalogue.alias_group(ingredient_id)
            if catalogue is not None
            else frozenset({ingredient_id})
        )
        hits = sorted(group & recipe_ids)
        return hits[0] if hits else None

    for lot in lots:
        if lot.name and normalize_name(lot.name) == norm:
            rid = to_recipe_id(lot.ingredient_id)
            if rid is not None:
                return rid, None

    if catalogue is not None and catalogue.ids_for_name(norm):
        return None, INGREDIENT_NOT_IN_RECIPE
    return None, INGREDIENT_NOT_IN_CATALOGUE


def _claim_agrees(kind: str, req: RequirementAssessment) -> Optional[str]:
    if kind == "available" and req.status != AVAILABLE:
        return AVAILABILITY_STATUS_MISMATCH
    if kind == "missing" and req.status not in (MISSING, INSUFFICIENT):
        return AVAILABILITY_STATUS_MISMATCH
    if kind == "expiring" and not (req.status == AVAILABLE and req.expiring_soon):
        return EXPIRING_CLAIM_MISMATCH
    return None


def _check_name_claims(
    rec: Mapping[str, Any],
    recipe: CanonicalRecipe,
    by_id: Mapping[int, RequirementAssessment],
    catalogue: Optional[IngredientCatalogue],
    lots: Sequence[Lot],
) -> List[VerificationIssue]:
    issues: List[VerificationIssue] = []
    for field_name, kind in CLAIM_FIELDS:
        if field_name not in rec or rec[field_name] is None:
            continue
        values = rec[field_name]
        if not isinstance(values, list):
            issues.append(
                VerificationIssue(
                    code=MALFORMED_CLAIMS,
                    field=field_name,
                    detail="expected a list of ingredient names",
                    value=_short(values),
                )
            )
            continue
        for value in values:
            if not isinstance(value, str):
                issues.append(
                    VerificationIssue(
                        code=MALFORMED_CLAIMS,
                        field=field_name,
                        detail="ingredient name is not a string",
                        value=_short(value),
                    )
                )
                continue
            iid, code = resolve_claim_name(value, recipe, catalogue, lots)
            if iid is None:
                issues.append(
                    VerificationIssue(
                        code=code or INGREDIENT_NOT_IN_CATALOGUE,
                        field=field_name,
                        detail=f"'{value}' does not resolve to an ingredient of "
                        f"recipe {recipe.recipe_id}",
                        value=value,
                    )
                )
                continue
            mismatch = _claim_agrees(kind, by_id[iid])
            if mismatch:
                issues.append(
                    VerificationIssue(
                        code=mismatch,
                        field=field_name,
                        detail=f"model listed '{value}' as {kind}; canonical status "
                        f"is {by_id[iid].status}"
                        + (
                            ""
                            if kind != "expiring"
                            else f" (expiring soon: {by_id[iid].expiring_soon})"
                        ),
                        value=value,
                    )
                )
    return issues


def _as_float(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _check_model_evidence(
    rec: Mapping[str, Any],
    recipe: CanonicalRecipe,
    by_id: Mapping[int, RequirementAssessment],
    catalogue: Optional[IngredientCatalogue],
) -> List[VerificationIssue]:
    """Check an optional model-supplied ``evidence`` array (M0 contract shape)."""

    if "evidence" not in rec or rec["evidence"] is None:
        return []
    evidence = rec["evidence"]
    if not isinstance(evidence, list):
        return [
            VerificationIssue(
                code=MALFORMED_EVIDENCE,
                field="evidence",
                detail="expected a list",
                value=_short(evidence),
            )
        ]

    issues: List[VerificationIssue] = []

    def add(code: str, detail: str, value: Any = None) -> None:
        issues.append(
            VerificationIssue(
                code=code,
                field="evidence",
                detail=detail,
                value=None if value is None else _short(value),
            )
        )

    seen: Set[int] = set()
    recipe_ids = recipe.ingredient_ids
    for item in evidence:
        if not isinstance(item, dict):
            add(MALFORMED_EVIDENCE, "evidence item is not an object", item)
            continue
        try:
            raw_id = item.get("ingredient_id")
            if isinstance(raw_id, bool):
                raise TypeError
            iid = int(raw_id)
        except (TypeError, ValueError):
            add(
                MALFORMED_EVIDENCE,
                "ingredient_id is not an integer",
                item.get("ingredient_id"),
            )
            continue

        if iid in seen:
            add(DUPLICATE_EVIDENCE, f"ingredient {iid} listed twice", iid)
        seen.add(iid)

        in_recipe = iid in recipe_ids
        in_catalogue = catalogue is None or iid in catalogue
        if not in_recipe:
            add(
                INGREDIENT_NOT_IN_RECIPE,
                f"ingredient {iid} is not in recipe {recipe.recipe_id}",
                item.get("ingredient_name"),
            )
        if not in_catalogue:
            add(
                INGREDIENT_NOT_IN_CATALOGUE,
                f"ingredient {iid} is not in the catalogue",
                item.get("ingredient_name"),
            )

        status = item.get("verification_status")
        if status not in ("verified", "unverified"):
            add(
                MISSING_VERIFICATION_STATUS,
                f"ingredient {iid} has no valid verification_status",
                status,
            )
            continue
        if status != "verified":
            continue
        if not in_recipe or not in_catalogue:
            add(
                UNSUPPORTED_VERIFIED_ASSERTION,
                f"ingredient {iid} is marked verified but has no canonical support",
                iid,
            )
            continue

        req = by_id[iid]
        if item.get("ingredient_name") != req.name:
            add(
                CANONICAL_NAME_MISMATCH,
                f"canonical name is '{req.name}'",
                item.get("ingredient_name"),
            )
        if item.get("availability") != req.status:
            add(
                AVAILABILITY_STATUS_MISMATCH,
                f"canonical availability is {req.status}",
                item.get("availability"),
            )
        claimed = _as_float(item.get("usable_quantity"))
        if claimed is None:
            add(
                MALFORMED_USABLE_QUANTITY,
                "usable_quantity is not a number",
                item.get("usable_quantity"),
            )
        elif abs(claimed - req.usable_quantity) > 1e-9:
            add(
                USABLE_QUANTITY_MISMATCH,
                f"canonical usable quantity is {req.usable_quantity:g}",
                claimed,
            )
        if item.get("expiry_evidence") != req.usable_expiry_dates:
            add(
                EXPIRY_EVIDENCE_MISMATCH,
                f"canonical usable expiry dates are {req.usable_expiry_dates}",
                item.get("expiry_evidence"),
            )

    if seen != set(recipe_ids):
        add(
            INCOMPLETE_RECIPE_EVIDENCE,
            "evidence does not cover exactly the recipe's ingredients",
            sorted(seen),
        )
    return issues


# Keyed by id() but holding the catalogue itself, so an id cannot be reused by a
# different catalogue while its entry is alive.
_prose_cache: Dict[
    int, Tuple[IngredientCatalogue, List[Tuple[str, "re.Pattern[str]"]]]
] = {}


def _prose_patterns(
    catalogue: IngredientCatalogue,
) -> List[Tuple[str, "re.Pattern[str]"]]:
    cached = _prose_cache.get(id(catalogue))
    if cached is not None and cached[0] is catalogue:
        return cached[1]
    names = sorted(
        {normalize_name(n) for n in catalogue.all_names()},
        key=lambda n: (-len(n), n),
    )
    patterns = [
        (n, re.compile(r"(?<![\w-])" + re.escape(n) + r"(?![\w-])"))
        for n in names
        if len(n) >= MIN_PROSE_NAME_LENGTH
    ]
    if len(_prose_cache) > 8:
        _prose_cache.clear()
    _prose_cache[id(catalogue)] = (catalogue, patterns)
    return patterns


def unlisted_ingredient_mentions(
    text: str, recipe: CanonicalRecipe, catalogue: Optional[IngredientCatalogue]
) -> List[str]:
    """Catalogue ingredient names in ``text`` that are not part of ``recipe``.

    A mention is ignored when it is part of one of the recipe's own ingredient
    names or of the recipe title ("butter" inside "salted butter").
    """

    if catalogue is None or not isinstance(text, str) or not text.strip():
        return []
    prose = normalize_name(text)
    own = [normalize_name(r.name) for r in recipe.requirements]
    own.append(normalize_name(recipe.name))
    found: List[str] = []
    for name, pattern in _prose_patterns(catalogue):
        if not pattern.search(prose):
            continue
        if any(name in o for o in own):
            continue
        if any(name in f for f in found):
            continue  # a longer mention already covers this one
        found.append(name)
    return found


def _short(value: Any, limit: int = 120) -> str:
    text = value if isinstance(value, str) else repr(value)
    return text if len(text) <= limit else text[: limit - 1] + "…"


# --------------------------------------------------
# Verification of a whole model response
# --------------------------------------------------
@dataclass
class VerifiedRecommendation:
    recipe_id: int
    recipe_name: str
    match_score: int
    ingredients_available: List[str]
    ingredients_missing: List[str]
    expiring_ingredients_used: List[str]
    reason: str
    evidence: List[IngredientEvidence]
    verification: RecommendationVerification
    assessment: RecipeAssessment = field(repr=False)

    def as_payload(self) -> Dict[str, Any]:
        return {
            "recipe_id": self.recipe_id,
            "recipe_name": self.recipe_name,
            "match_score": self.match_score,
            "ingredients_available": self.ingredients_available,
            "ingredients_missing": self.ingredients_missing,
            "expiring_ingredients_used": self.expiring_ingredients_used,
            "reason": self.reason,
            "evidence": self.evidence,
            "verification": self.verification,
        }


@dataclass
class VerificationOutcome:
    accepted: List[VerifiedRecommendation]
    rejected: List[RejectedRecommendation]

    @property
    def repaired_count(self) -> int:
        return sum(1 for a in self.accepted if a.verification.status == "repaired")


def _parse_recipe_id(value: Any) -> Optional[int]:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value.strip())
    return None


def verify_one(
    rec: Mapping[str, Any],
    recipe: CanonicalRecipe,
    lots: Sequence[Lot],
    as_of: date,
    catalogue: Optional[IngredientCatalogue],
) -> Tuple[Optional[VerifiedRecommendation], Optional[RejectedRecommendation]]:
    """Verify a single proposal whose recipe id is already known to be supplied."""

    assessment = assess_recipe(recipe, lots, as_of, catalogue)
    if not assessment.eligible:
        return None, RejectedRecommendation(
            recipe_id=recipe.recipe_id,
            recipe_name=recipe.name,
            reasons=assessment.exclusion_reasons,
        )

    by_id = {r.ingredient_id: r for r in assessment.requirements}
    issues: List[VerificationIssue] = []

    proposed_name = rec.get("recipe_name")
    if proposed_name != recipe.name:
        issues.append(
            VerificationIssue(
                code=RECIPE_NAME_MISMATCH,
                field="recipe_name",
                detail=f"canonical name for recipe {recipe.recipe_id} is "
                f"'{recipe.name}'",
                value=_short(proposed_name),
            )
        )

    issues.extend(_check_name_claims(rec, recipe, by_id, catalogue, lots))
    issues.extend(_check_model_evidence(rec, recipe, by_id, catalogue))

    model_reason = rec.get("reason")
    if isinstance(model_reason, str):
        for mention in unlisted_ingredient_mentions(model_reason, recipe, catalogue):
            issues.append(
                VerificationIssue(
                    code=REASON_MENTIONS_UNLISTED_INGREDIENT,
                    field="reason",
                    detail=f"reason mentions '{mention}', which recipe "
                    f"{recipe.recipe_id} does not use",
                    value=mention,
                )
            )

    claim_issues = [i for i in issues if i.code != RECIPE_NAME_MISMATCH]
    use_model_reason = (
        not claim_issues
        and isinstance(model_reason, str)
        and model_reason.strip() != ""
    )
    reason = model_reason.strip() if use_model_reason else canonical_reason(assessment)

    reqs = assessment.requirements
    verified = VerifiedRecommendation(
        recipe_id=recipe.recipe_id,
        recipe_name=recipe.name,
        match_score=assessment.match_score(),
        ingredients_available=[r.name for r in reqs if r.status == AVAILABLE],
        ingredients_missing=[
            r.name for r in reqs if r.status in (MISSING, INSUFFICIENT)
        ],
        expiring_ingredients_used=[r.name for r in reqs if r.expiring_soon],
        reason=reason,
        evidence=[build_evidence(r, catalogue) for r in reqs],
        verification=RecommendationVerification(
            status="repaired" if issues else "verified",
            reason_source="model" if use_model_reason else "canonical",
            issues=issues,
        ),
        assessment=assessment,
    )
    return verified, None


def verify_recommendations(
    raw: Any,
    supplied: Mapping[int, CanonicalRecipe],
    lots: Sequence[Lot],
    as_of: date,
    catalogue: Optional[IngredientCatalogue],
    max_results: Optional[int] = None,
    known_recipes: Optional[Mapping[int, CanonicalRecipe]] = None,
) -> VerificationOutcome:
    """Verify the model's ``recommendations`` value against canonical data.

    ``supplied`` are the recipes the model was shown for this request; nothing
    outside it can be emitted. ``known_recipes`` (optional, e.g. the whole
    dataset) only enriches the rejection report for ids outside ``supplied``.
    """

    accepted: List[VerifiedRecommendation] = []
    rejected: List[RejectedRecommendation] = []

    if not isinstance(raw, list):
        rejected.append(RejectedRecommendation(reasons=[MALFORMED_RESPONSE]))
        return VerificationOutcome(accepted, rejected)

    seen: Set[int] = set()
    for rec in raw:
        if not isinstance(rec, dict):
            rejected.append(RejectedRecommendation(reasons=[MALFORMED_RECOMMENDATION]))
            continue
        rid = _parse_recipe_id(rec.get("recipe_id"))
        name = (
            rec.get("recipe_name") if isinstance(rec.get("recipe_name"), str) else None
        )
        if rid is None:
            rejected.append(
                RejectedRecommendation(
                    recipe_name=name, reasons=[MALFORMED_RECOMMENDATION]
                )
            )
            continue
        recipe = supplied.get(rid)
        if recipe is None:
            reasons = [UNKNOWN_RECIPE_ID]
            other = (known_recipes or {}).get(rid)
            if other is not None:
                gate = assess_recipe(other, lots, as_of, catalogue)
                reasons.extend(gate.exclusion_reasons)
            rejected.append(
                RejectedRecommendation(recipe_id=rid, recipe_name=name, reasons=reasons)
            )
            continue
        if rid in seen:
            rejected.append(
                RejectedRecommendation(
                    recipe_id=rid, recipe_name=recipe.name, reasons=[DUPLICATE_RECIPE]
                )
            )
            continue
        seen.add(rid)

        verified, refusal = verify_one(rec, recipe, lots, as_of, catalogue)
        if refusal is not None:
            rejected.append(refusal)
            continue
        assert verified is not None
        if max_results is not None and len(accepted) >= max_results:
            rejected.append(
                RejectedRecommendation(
                    recipe_id=rid,
                    recipe_name=recipe.name,
                    reasons=[EXCEEDS_REQUESTED_COUNT],
                )
            )
            continue
        accepted.append(verified)

    return VerificationOutcome(accepted, rejected)


def verify_shopping_suggestions(
    raw: Any, catalogue: Optional[IngredientCatalogue]
) -> Tuple[List[str], List[str]]:
    """Keep only suggestions that name a catalogue ingredient exactly.

    Returns ``(kept_canonical_names, dropped_values)``.
    """

    if not isinstance(raw, list):
        return [], [] if raw in (None, []) else [_short(raw)]
    kept: List[str] = []
    dropped: List[str] = []
    seen: Set[str] = set()
    for value in raw:
        if not isinstance(value, str):
            dropped.append(_short(value))
            continue
        if catalogue is None:
            canonical = value.strip()
        else:
            ids = catalogue.ids_for_name(value)
            if not ids:
                dropped.append(value)
                continue
            canonical = catalogue.name_of(min(ids)) or value.strip()
        key = normalize_name(canonical)
        if key and key not in seen:
            seen.add(key)
            kept.append(canonical)
    return kept, dropped


def summarize(accepted: Iterable[VerifiedRecommendation]) -> str:
    """Deterministic overall reasoning used when the model's cannot be trusted."""

    accepted = list(accepted)
    if not accepted:
        return "No recipe passed the food-safety and evidence checks for this pantry."
    names = ", ".join(a.recipe_name for a in accepted)
    expiring = sorted({n for a in accepted for n in a.expiring_ingredients_used})
    text = f"Recommended from verified pantry evidence: {names}."
    if expiring:
        text += f" These use ingredients expiring soon: {', '.join(expiring)}."
    return text
