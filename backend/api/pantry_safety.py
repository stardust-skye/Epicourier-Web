"""
pantry_safety.py — deterministic expiry gate for inventory recommendations
(Project 3, M1).

The inherited recommender asked Gemini, in prompt text, to "NEVER recommend
recipes that ONLY use EXPIRED items". Nothing checked that it obeyed. This module
moves the rule into application code that is pure, has no I/O, and can be tested
without a model.

Rule ``expiry-evidence-v1`` (shared with ``p3/eval`` and with the receipt-v1
``isUsable`` rule in ``web/src/types/receipt.ts``):

1. A lot is *usable* on ``as_of`` iff it has no expiry date, or its expiry date
   is on or after ``as_of``. A lot expiring today is usable today.
2. An expired lot contributes **zero** usable quantity.
3. A lot whose expiry date cannot be parsed, or whose quantity is not a finite
   positive number, also contributes zero (fail closed): safety cannot be shown.
4. For each recipe requirement the ingredient is classified as
   ``available``   usable stock meets the requirement;
   ``expired_only`` usable stock does not, but expired stock would have — the
                    user holds the food, and only unusable stock of it;
   ``unverified_expiry`` as ``expired_only`` but at least one of the unusable
                    lots has an unreadable date;
   ``insufficient`` some usable stock, not enough;
   ``missing``      nothing usable and nothing unusable that would cover it.
5. A recipe with any ``expired_only`` or ``unverified_expiry`` requirement is
   **ineligible**. It must not be recommended, whatever a model says.

Matching between inventory and recipe requirements is by catalogue id, widened
only to the exact alias group (see ``recipe_catalogue``).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, FrozenSet, Iterable, List, Optional, Sequence, Tuple

from api.recipe_catalogue import CanonicalRecipe, IngredientCatalogue, RecipeRequirement

RULE_VERSION = "expiry-evidence-v1"
EXPIRING_SOON_DAYS = 3  # matches the prompt's "⚠️ EXPIRING SOON" band

# Lot classification
LOT_NO_DATE = "no_date"
LOT_FRESH = "fresh"
LOT_EXPIRED = "expired"
LOT_INVALID_DATE = "invalid_date"
LOT_INVALID_QUANTITY = "invalid_quantity"

# Requirement classification
AVAILABLE = "available"
EXPIRED_ONLY = "expired_only"
UNVERIFIED_EXPIRY = "unverified_expiry"
INSUFFICIENT = "insufficient"
MISSING = "missing"

UNSAFE_STATUSES = frozenset({EXPIRED_ONLY, UNVERIFIED_EXPIRY})

# Exclusion reason codes (shared vocabulary with p3/eval where they overlap)
REASON_EXPIRED_ONLY = "expired_only_requirement"
REASON_INVALID_EXPIRY = "invalid_expiry_date"


class InvalidAsOfDate(ValueError):
    """The reference date itself is unusable; nothing can be judged."""


def parse_as_of(value: Any) -> date:
    """Normalise the request's reference date. Raises ``InvalidAsOfDate``."""

    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip()[:10])
        except ValueError:
            pass
    raise InvalidAsOfDate(f"as_of_date is not an ISO date: {value!r}")


def parse_expiry(value: Any) -> Tuple[Optional[date], bool]:
    """Return ``(date_or_None, is_valid)``.

    ``None`` and blank strings mean "no expiry recorded" and are valid.
    ``YYYY-MM-DD`` and full ISO datetimes are accepted (the date part is used).
    Anything else is invalid.
    """

    if value is None:
        return None, True
    if isinstance(value, datetime):
        return value.date(), True
    if isinstance(value, date):
        return value, True
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None, True
        try:
            return date.fromisoformat(text), True
        except ValueError:
            pass
        try:
            return datetime.fromisoformat(text.replace("Z", "+00:00")).date(), True
        except ValueError:
            return None, False
    return None, False


def _finite_positive(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return None
    try:
        q = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(q) or q <= 0:
        return None
    return q


@dataclass(frozen=True)
class Lot:
    """One purchase/row of an ingredient, normalised against ``as_of``."""

    index: int  # position in the request, for stable reporting
    ingredient_id: int
    name: str
    quantity: float  # 0.0 when the supplied quantity was invalid
    unit: Optional[str]
    expiration_date: Optional[date]
    raw_expiration: Optional[str]
    status: str  # one of LOT_*
    lot_id: Optional[str] = None

    @property
    def usable(self) -> bool:
        return self.status in (LOT_NO_DATE, LOT_FRESH)

    def days_until_expiry(self, as_of: date) -> Optional[int]:
        if self.expiration_date is None:
            return None
        return (self.expiration_date - as_of).days


def _get(item: Any, key: str, default: Any = None) -> Any:
    if isinstance(item, dict):
        return item.get(key, default)
    return getattr(item, key, default)


def normalize_lots(items: Iterable[Any], as_of: date) -> List[Lot]:
    """Classify every inventory row. Order of the result follows the input."""

    lots: List[Lot] = []
    for index, item in enumerate(items):
        raw_exp = _get(item, "expiration_date")
        exp, exp_ok = parse_expiry(raw_exp)
        qty = _finite_positive(_get(item, "quantity"))
        if qty is None:
            status = LOT_INVALID_QUANTITY
        elif not exp_ok:
            status = LOT_INVALID_DATE
        elif exp is None:
            status = LOT_NO_DATE
        elif exp >= as_of:
            status = LOT_FRESH
        else:
            status = LOT_EXPIRED
        lot_id = _get(item, "lot_id")
        lots.append(
            Lot(
                index=index,
                ingredient_id=int(_get(item, "ingredient_id")),
                name=str(_get(item, "name", "") or ""),
                quantity=qty if qty is not None else 0.0,
                unit=_get(item, "unit"),
                expiration_date=exp if exp_ok else None,
                raw_expiration=None if raw_exp is None else str(raw_exp),
                status=status,
                lot_id=None if lot_id is None else str(lot_id),
            )
        )
    return lots


def _unit_key(unit: Optional[str]) -> Optional[str]:
    if unit is None:
        return None
    text = str(unit).strip().casefold()
    return text or None


def _meets(quantity: float, required: Optional[float]) -> bool:
    if required is None:
        return quantity > 0
    return quantity >= required


@dataclass(frozen=True)
class RequirementAssessment:
    """What the pantry can and cannot supply for one recipe requirement."""

    ingredient_id: int
    name: str
    status: str
    required_quantity: Optional[float]
    usable_quantity: float
    unusable_quantity: float
    unit: Optional[str]
    usable_lots: Tuple[Lot, ...]
    unusable_lots: Tuple[Lot, ...]
    expiring_soon: bool
    mixed_units: bool
    matched_ingredient_ids: FrozenSet[int]

    @property
    def usable_expiry_dates(self) -> List[str]:
        """Sorted ISO dates of usable, dated lots (the evidence the UI shows)."""

        return sorted(
            lot.expiration_date.isoformat()
            for lot in self.usable_lots
            if lot.expiration_date is not None
        )


def assess_requirement(
    requirement: RecipeRequirement,
    lots: Sequence[Lot],
    as_of: date,
    catalogue: Optional[IngredientCatalogue] = None,
) -> RequirementAssessment:
    """Classify one requirement against the normalised lots."""

    if catalogue is not None:
        ids = catalogue.alias_group(requirement.ingredient_id)
    else:
        ids = frozenset({requirement.ingredient_id})

    matching = [lot for lot in lots if lot.ingredient_id in ids]
    req_unit = _unit_key(requirement.unit)

    def counts(lot: Lot) -> bool:
        # When the requirement names a unit, only lots in that unit (or with no
        # unit recorded) are comparable. Presence-based requirements count all.
        if requirement.required_quantity is None or req_unit is None:
            return True
        lu = _unit_key(lot.unit)
        return lu is None or lu == req_unit

    usable = tuple(lot for lot in matching if lot.usable and counts(lot))
    unusable = tuple(
        lot
        for lot in matching
        if not lot.usable and lot.status != LOT_INVALID_QUANTITY and counts(lot)
    )

    usable_qty = sum(lot.quantity for lot in usable)
    unusable_qty = sum(lot.quantity for lot in unusable)

    units = {_unit_key(lot.unit) for lot in usable}
    mixed = len(units) > 1
    if req_unit is not None:
        unit = requirement.unit
    elif len(units) == 1:
        unit = next(iter(usable)).unit
    else:
        unit = None

    required = requirement.required_quantity
    if _meets(usable_qty, required):
        status = AVAILABLE
    elif _meets(usable_qty + unusable_qty, required) and unusable:
        if any(lot.status == LOT_INVALID_DATE for lot in unusable):
            status = UNVERIFIED_EXPIRY
        else:
            status = EXPIRED_ONLY
    elif usable_qty > 0:
        status = INSUFFICIENT
    else:
        status = MISSING

    expiring_soon = status == AVAILABLE and any(
        lot.expiration_date is not None
        and 0 <= (lot.expiration_date - as_of).days <= EXPIRING_SOON_DAYS
        for lot in usable
    )

    return RequirementAssessment(
        ingredient_id=requirement.ingredient_id,
        name=requirement.name,
        status=status,
        required_quantity=required,
        usable_quantity=usable_qty,
        unusable_quantity=unusable_qty,
        unit=None if mixed and req_unit is None else unit,
        usable_lots=usable,
        unusable_lots=unusable,
        expiring_soon=expiring_soon,
        mixed_units=mixed,
        matched_ingredient_ids=frozenset(lot.ingredient_id for lot in matching),
    )


@dataclass(frozen=True)
class RecipeAssessment:
    recipe: CanonicalRecipe
    requirements: Tuple[RequirementAssessment, ...]

    @property
    def eligible(self) -> bool:
        return not any(r.status in UNSAFE_STATUSES for r in self.requirements)

    @property
    def exclusion_reasons(self) -> List[str]:
        reasons = []
        if any(r.status == EXPIRED_ONLY for r in self.requirements):
            reasons.append(REASON_EXPIRED_ONLY)
        if any(r.status == UNVERIFIED_EXPIRY for r in self.requirements):
            reasons.append(REASON_INVALID_EXPIRY)
        return reasons

    @property
    def available_count(self) -> int:
        return sum(1 for r in self.requirements if r.status == AVAILABLE)

    @property
    def expiring_count(self) -> int:
        return sum(1 for r in self.requirements if r.expiring_soon)

    @property
    def coverage(self) -> float:
        if not self.requirements:
            return 0.0
        return self.available_count / len(self.requirements)

    def match_score(self) -> int:
        """The prompt's own scoring guideline, computed from evidence.

        base = available / required * 100; +10 for one expiring item used,
        +15 for two or more; clamped to 0..100.
        """

        base = self.coverage * 100
        bonus = (
            15 if self.expiring_count >= 2 else 10 if self.expiring_count == 1 else 0
        )
        return int(max(0, min(100, round(base + bonus))))


def assess_recipe(
    recipe: CanonicalRecipe,
    lots: Sequence[Lot],
    as_of: date,
    catalogue: Optional[IngredientCatalogue] = None,
) -> RecipeAssessment:
    return RecipeAssessment(
        recipe=recipe,
        requirements=tuple(
            assess_requirement(req, lots, as_of, catalogue)
            for req in recipe.requirements
        ),
    )


def is_recipe_safe(
    recipe: CanonicalRecipe,
    inventory: Iterable[Any],
    as_of: Any,
    catalogue: Optional[IngredientCatalogue] = None,
) -> bool:
    """Convenience predicate: the whole gate in one call."""

    day = parse_as_of(as_of)
    return assess_recipe(
        recipe, normalize_lots(inventory, day), day, catalogue
    ).eligible


def rank_safe_candidates(
    recipes: Iterable[CanonicalRecipe],
    lots: Sequence[Lot],
    as_of: date,
    catalogue: Optional[IngredientCatalogue] = None,
    limit: Optional[int] = None,
) -> Tuple[List[RecipeAssessment], List[RecipeAssessment]]:
    """Split recipes into (eligible, ineligible) with a deterministic order.

    Eligible recipes are ordered by expiring-soon usage, then coverage, then id,
    so the model is shown the most useful safe candidates first. The order does
    not depend on input order.
    """

    eligible: List[RecipeAssessment] = []
    ineligible: List[RecipeAssessment] = []
    for recipe in recipes:
        a = assess_recipe(recipe, lots, as_of, catalogue)
        (eligible if a.eligible else ineligible).append(a)
    eligible.sort(key=lambda a: (-a.expiring_count, -a.coverage, a.recipe.recipe_id))
    ineligible.sort(key=lambda a: a.recipe.recipe_id)
    if limit is not None:
        eligible = eligible[:limit]
    return eligible, ineligible
