"""
recommendation_evidence.py — structured evidence returned with each inventory
recommendation (Project 3, M1 + M3).

The natural-language ``reason`` is presentation only. These models are what the
UI uses for ingredient lists and safety badges, and every value in them is
computed by the server from canonical data and the request's inventory — never
copied from model output.

Field names match the Project 3 M0 contract in ``p3/eval/corpus/cases.json``
(``ingredient_id``, ``ingredient_name``, ``availability``, ``usable_quantity``,
``expiry_evidence``, ``verification_status``).
"""

from __future__ import annotations

from typing import List, Literal, Optional

from pydantic import BaseModel, Field

Availability = Literal[
    "available", "insufficient", "missing", "expired_only", "unverified_expiry"
]


class LotEvidence(BaseModel):
    """One inventory row that matched a recipe ingredient."""

    lot_id: Optional[str] = None
    ingredient_id: int
    quantity: float
    unit: Optional[str] = None
    expiration_date: Optional[str] = None
    usable: bool
    status: Literal["no_date", "fresh", "expired", "invalid_date"]


class IngredientEvidence(BaseModel):
    """Server-computed facts about one canonical recipe ingredient."""

    ingredient_id: int
    ingredient_name: str
    availability: Availability
    usable_quantity: Optional[float] = Field(
        default=None,
        description="Sum of usable lots; null when usable lots use mixed units.",
    )
    unit: Optional[str] = None
    expiry_evidence: List[str] = Field(
        default_factory=list,
        description="Sorted expiry dates of the usable lots (ISO).",
    )
    expiring_soon: bool = False
    excluded_quantity: float = Field(
        default=0.0, description="Quantity held only in expired/undatable lots."
    )
    lots: List[LotEvidence] = Field(default_factory=list)
    verification_status: Literal["verified", "unverified"]


class VerificationIssue(BaseModel):
    """A model assertion the verifier could not accept as stated."""

    code: str
    field: str
    detail: str
    value: Optional[str] = None


class RecommendationVerification(BaseModel):
    """How the server treated the model's proposal for this recipe."""

    status: Literal["verified", "repaired"]
    reason_source: Literal["model", "canonical"]
    issues: List[VerificationIssue] = Field(default_factory=list)


class ExcludedLot(BaseModel):
    """An inventory row that contributed zero usable quantity."""

    lot_id: Optional[str] = None
    ingredient_id: int
    name: str
    expiration_date: Optional[str] = None
    reason: Literal["expired", "invalid_date", "invalid_quantity"]


class RejectedRecommendation(BaseModel):
    """A recipe the model proposed that the server refused to emit."""

    recipe_id: Optional[int] = None
    recipe_name: Optional[str] = None
    reasons: List[str]


class SafetyReport(BaseModel):
    """Response-level account of what the deterministic gates did."""

    rule_version: str
    as_of_date: str
    catalogue_version: str
    requested: int
    returned: int
    eligible_candidates: int
    ineligible_candidates: int
    excluded_lots: List[ExcludedLot] = Field(default_factory=list)
    rejected: List[RejectedRecommendation] = Field(default_factory=list)
    dropped_shopping_suggestions: List[str] = Field(default_factory=list)
    notice: Optional[str] = None
