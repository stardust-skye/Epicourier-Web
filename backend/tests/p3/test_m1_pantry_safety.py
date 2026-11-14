"""
Project 3 M1 — the deterministic expiry gate (api/pantry_safety.py).

Every rule in the module docstring has at least one test here. None of these
tests touch Gemini, Supabase, or the network.
"""

import math
import random
from datetime import date, datetime

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from api.pantry_safety import (
    AVAILABLE,
    EXPIRED_ONLY,
    INSUFFICIENT,
    LOT_EXPIRED,
    LOT_FRESH,
    LOT_INVALID_DATE,
    LOT_INVALID_QUANTITY,
    LOT_NO_DATE,
    MISSING,
    REASON_EXPIRED_ONLY,
    REASON_INVALID_EXPIRY,
    RULE_VERSION,
    UNVERIFIED_EXPIRY,
    InvalidAsOfDate,
    assess_recipe,
    assess_requirement,
    is_recipe_safe,
    normalize_lots,
    parse_as_of,
    parse_expiry,
    rank_safe_candidates,
)
from api.recipe_catalogue import RecipeRequirement
from tests.p3.helpers import AS_OF, catalogue, day, lot, recipe

EGGS = RecipeRequirement(ingredient_id=1, name="Eggs")


def status_of(requirement, lots, cat=None):
    return assess_requirement(
        requirement, normalize_lots(lots, AS_OF), AS_OF, cat
    ).status


# --------------------------------------------------
# Date parsing and the date boundary
# --------------------------------------------------
class TestDateParsing:
    def test_rule_version_matches_the_m0_corpus(self):
        assert RULE_VERSION == "expiry-evidence-v1"

    @pytest.mark.parametrize(
        "value, expected",
        [
            ("2026-11-10", date(2026, 11, 10)),
            ("2026-11-10T23:59:59", date(2026, 11, 10)),
            ("2026-11-10T08:00:00Z", date(2026, 11, 10)),
            ("  2026-11-10  ", date(2026, 11, 10)),
            (date(2026, 11, 10), date(2026, 11, 10)),
            (datetime(2026, 11, 10, 7, 30), date(2026, 11, 10)),
        ],
    )
    def test_accepts_iso_dates_and_datetimes(self, value, expected):
        assert parse_expiry(value) == (expected, True)

    @pytest.mark.parametrize("value", [None, "", "   "])
    def test_missing_expiry_is_valid_and_dateless(self, value):
        assert parse_expiry(value) == (None, True)

    @pytest.mark.parametrize(
        "value",
        ["yesterday", "2026-13-01", "11/10/2026", "2026-02-30", 20261110, [], {}],
    )
    def test_unreadable_expiry_is_invalid(self, value):
        assert parse_expiry(value) == (None, False)

    def test_as_of_accepts_date_datetime_and_string(self):
        assert parse_as_of("2026-11-10") == AS_OF
        assert parse_as_of(datetime(2026, 11, 10, 22, 0)) == AS_OF
        assert parse_as_of(AS_OF) == AS_OF

    @pytest.mark.parametrize("value", [None, "", "not a date", 0])
    def test_unusable_as_of_raises(self, value):
        with pytest.raises(InvalidAsOfDate):
            parse_as_of(value)


class TestLotClassification:
    def test_expiry_yesterday_is_expired(self):
        assert normalize_lots([lot(1, expires=day(-1))], AS_OF)[0].status == LOT_EXPIRED

    def test_expiry_today_is_still_usable(self):
        (only,) = normalize_lots([lot(1, expires=day(0))], AS_OF)
        assert only.status == LOT_FRESH and only.usable

    def test_expiry_tomorrow_is_usable(self):
        assert normalize_lots([lot(1, expires=day(1))], AS_OF)[0].usable

    def test_no_expiry_is_usable(self):
        (only,) = normalize_lots([lot(1, expires=None)], AS_OF)
        assert only.status == LOT_NO_DATE and only.usable

    def test_invalid_date_is_not_usable(self):
        (only,) = normalize_lots([lot(1, expires="soon")], AS_OF)
        assert only.status == LOT_INVALID_DATE and not only.usable

    @pytest.mark.parametrize(
        "qty", [0, -1, float("nan"), float("inf"), "abc", None, True]
    )
    def test_non_positive_or_non_finite_quantity_is_excluded(self, qty):
        (only,) = normalize_lots([lot(1, quantity=qty)], AS_OF)
        assert only.status == LOT_INVALID_QUANTITY
        assert only.quantity == 0.0 and not only.usable

    def test_accepts_pydantic_like_objects(self):
        from api.inventory_recommender import InventoryItem

        item = InventoryItem(
            ingredient_id=1, name="Eggs", quantity=6, expiration_date=day(2)
        )
        (only,) = normalize_lots([item], AS_OF)
        assert only.ingredient_id == 1 and only.quantity == 6 and only.usable


# --------------------------------------------------
# Requirement classification
# --------------------------------------------------
class TestRequirementStatus:
    def test_expired_only_stock(self):
        assert status_of(EGGS, [lot(1, 6, day(-1))]) == EXPIRED_ONLY

    def test_expired_stock_contributes_zero_usable_quantity(self):
        a = assess_requirement(EGGS, normalize_lots([lot(1, 6, day(-3))], AS_OF), AS_OF)
        assert a.usable_quantity == 0
        assert a.unusable_quantity == 6

    def test_mixed_expired_and_fresh_is_available_from_fresh_only(self):
        lots = normalize_lots([lot(1, 4, day(-1)), lot(1, 2, day(5))], AS_OF)
        a = assess_requirement(EGGS, lots, AS_OF)
        assert a.status == AVAILABLE
        assert a.usable_quantity == 2
        assert a.usable_expiry_dates == [day(5)]

    def test_expiring_today_counts_as_available(self):
        assert status_of(EGGS, [lot(1, 6, day(0))]) == AVAILABLE

    def test_missing_expiry_counts_as_available(self):
        assert status_of(EGGS, [lot(1, 6, None)]) == AVAILABLE

    def test_nothing_held_is_missing(self):
        assert status_of(EGGS, [lot(2, 6, None)]) == MISSING

    def test_invalid_date_only_is_unverified_not_available(self):
        assert status_of(EGGS, [lot(1, 6, "soon")]) == UNVERIFIED_EXPIRY

    def test_invalid_date_beside_expired_is_still_unverified(self):
        assert (
            status_of(EGGS, [lot(1, 1, day(-2)), lot(1, 1, "??")]) == UNVERIFIED_EXPIRY
        )

    def test_invalid_quantity_lot_is_ignored_entirely(self):
        # A zero-quantity expired row must not turn "missing" into "expired_only".
        assert status_of(EGGS, [lot(1, 0, day(-2))]) == MISSING

    def test_quantity_threshold_with_fresh_enough(self):
        req = RecipeRequirement(1, "Eggs", required_quantity=3)
        assert status_of(req, [lot(1, 3, day(1))]) == AVAILABLE

    def test_quantity_threshold_with_too_little_fresh(self):
        req = RecipeRequirement(1, "Eggs", required_quantity=3)
        assert status_of(req, [lot(1, 2, day(1))]) == INSUFFICIENT

    def test_fresh_topped_up_only_by_expired_is_expired_only(self):
        # The recipe could only be made by using the expired lot.
        req = RecipeRequirement(1, "Eggs", required_quantity=3)
        assert status_of(req, [lot(1, 2, day(1)), lot(1, 5, day(-1))]) == EXPIRED_ONLY

    def test_too_little_even_with_expired_is_insufficient(self):
        req = RecipeRequirement(1, "Eggs", required_quantity=10)
        assert status_of(req, [lot(1, 2, day(1)), lot(1, 1, day(-1))]) == INSUFFICIENT

    def test_unit_bound_requirement_ignores_other_units(self):
        req = RecipeRequirement(1, "Eggs", required_quantity=200, unit="g")
        a = assess_requirement(
            req, normalize_lots([lot(1, 500, None, unit="ml")], AS_OF), AS_OF
        )
        assert a.status == MISSING

    def test_mixed_units_report_no_single_unit(self):
        lots = normalize_lots(
            [lot(1, 1, None, unit="dozen"), lot(1, 3, None, unit="pcs")], AS_OF
        )
        a = assess_requirement(EGGS, lots, AS_OF)
        assert a.status == AVAILABLE and a.mixed_units and a.unit is None

    def test_expiring_soon_window_is_three_days_inclusive(self):
        soon = assess_requirement(
            EGGS, normalize_lots([lot(1, 1, day(3))], AS_OF), AS_OF
        )
        later = assess_requirement(
            EGGS, normalize_lots([lot(1, 1, day(4))], AS_OF), AS_OF
        )
        assert soon.expiring_soon and not later.expiring_soon

    def test_alias_ids_count_as_the_same_food(self):
        cat = catalogue()
        oil = RecipeRequirement(6, "Olive Oil")
        # Lot recorded under alias id 7 ("olive  oil").
        assert status_of(oil, [lot(7, 1, None)], cat) == AVAILABLE
        # Without the catalogue there is no alias knowledge: exact id only.
        assert status_of(oil, [lot(7, 1, None)]) == MISSING

    def test_expired_alias_lot_makes_requirement_expired_only(self):
        cat = catalogue()
        assert (
            status_of(RecipeRequirement(6, "Olive Oil"), [lot(7, 1, day(-1))], cat)
            == EXPIRED_ONLY
        )


# --------------------------------------------------
# Recipe-level gate
# --------------------------------------------------
class TestRecipeGate:
    def test_recipe_with_an_expired_only_ingredient_is_ineligible(self):
        r = recipe(1, "Omelette", [1, 2])
        a = assess_recipe(
            r, normalize_lots([lot(1, 6, day(-1)), lot(2, 1, None)], AS_OF), AS_OF
        )
        assert not a.eligible
        assert a.exclusion_reasons == [REASON_EXPIRED_ONLY]

    def test_recipe_using_only_expired_stock_is_ineligible(self):
        r = recipe(1, "Omelette", [1, 2])
        lots = [lot(1, 6, day(-1)), lot(2, 1, day(-5))]
        assert not is_recipe_safe(r, lots, AS_OF)

    def test_invalid_date_makes_recipe_ineligible_with_its_own_reason(self):
        r = recipe(1, "Omelette", [1])
        a = assess_recipe(r, normalize_lots([lot(1, 6, "bad")], AS_OF), AS_OF)
        assert a.exclusion_reasons == [REASON_INVALID_EXPIRY]

    def test_missing_ingredients_do_not_make_a_recipe_unsafe(self):
        r = recipe(1, "Omelette", [1, 2, 3])
        assert is_recipe_safe(r, [lot(1, 6, day(2))], AS_OF)

    def test_fresh_replacement_restores_eligibility(self):
        r = recipe(1, "Omelette", [1])
        assert is_recipe_safe(r, [lot(1, 6, day(-1)), lot(1, 6, day(1))], AS_OF)

    def test_expiry_on_as_of_date_is_eligible(self):
        assert is_recipe_safe(
            recipe(1, "Omelette", [1]), [lot(1, 1, day(0))], "2026-11-10"
        )

    def test_match_score_follows_the_prompt_guideline(self):
        r = recipe(1, "Cake", [1, 2, 3, 4])
        lots = normalize_lots(
            [lot(1, 1, day(1)), lot(2, 1, day(2)), lot(3, 1, None)], AS_OF
        )
        a = assess_recipe(r, lots, AS_OF)
        # 3/4 available = 75, two expiring soon = +15
        assert a.match_score() == 90

    def test_match_score_is_capped_at_100(self):
        r = recipe(1, "Toast", [1, 2])
        lots = normalize_lots([lot(1, 1, day(0)), lot(2, 1, day(1))], AS_OF)
        assert assess_recipe(r, lots, AS_OF).match_score() == 100


class TestCandidateRanking:
    def test_split_and_order(self):
        safe_a = recipe(10, "A", [1])
        safe_b = recipe(11, "B", [2, 3])
        unsafe = recipe(12, "C", [4])
        lots = normalize_lots(
            [lot(1, 1, day(1)), lot(2, 1, None), lot(3, 1, None), lot(4, 1, day(-1))],
            AS_OF,
        )
        eligible, ineligible = rank_safe_candidates(
            [unsafe, safe_b, safe_a], lots, AS_OF
        )
        # A uses an expiring item, so it outranks B despite equal coverage.
        assert [a.recipe.recipe_id for a in eligible] == [10, 11]
        assert [a.recipe.recipe_id for a in ineligible] == [12]

    def test_limit_applies_to_eligible_only(self):
        recipes = [recipe(i, f"R{i}", [1]) for i in range(20, 30)]
        eligible, _ = rank_safe_candidates(recipes, [], AS_OF, limit=3)
        assert [a.recipe.recipe_id for a in eligible] == [20, 21, 22]


# --------------------------------------------------
# Properties
# --------------------------------------------------
lot_strategy = st.builds(
    lot,
    ingredient_id=st.integers(min_value=1, max_value=4),
    quantity=st.floats(min_value=0.5, max_value=50, allow_nan=False),
    expires=st.one_of(st.none(), st.integers(min_value=-10, max_value=10).map(day)),
)


@settings(max_examples=200, deadline=None)
@given(lots=st.lists(lot_strategy, max_size=12), seed=st.integers())
def test_property_gate_is_independent_of_input_order(lots, seed):
    r = recipe(1, "R", [1, 2, 3])
    shuffled = list(lots)
    random.Random(seed).shuffle(shuffled)
    a = assess_recipe(r, normalize_lots(lots, AS_OF), AS_OF)
    b = assess_recipe(r, normalize_lots(shuffled, AS_OF), AS_OF)
    assert a.eligible == b.eligible
    assert [x.status for x in a.requirements] == [x.status for x in b.requirements]
    for x, y in zip(a.requirements, b.requirements):
        assert math.isclose(x.usable_quantity, y.usable_quantity)
        assert x.usable_expiry_dates == y.usable_expiry_dates


@settings(max_examples=200, deadline=None)
@given(lots=st.lists(lot_strategy, max_size=12))
def test_property_usable_quantity_is_exactly_the_unexpired_stock(lots):
    for iid in (1, 2, 3, 4):
        a = assess_requirement(
            RecipeRequirement(iid, "x"), normalize_lots(lots, AS_OF), AS_OF
        )
        expected = sum(
            x["quantity"]
            for x in lots
            if x["ingredient_id"] == iid
            and (
                x["expiration_date"] is None
                or x["expiration_date"] >= AS_OF.isoformat()
            )
        )
        assert math.isclose(a.usable_quantity, expected, abs_tol=1e-9)
        assert all(d >= AS_OF.isoformat() for d in a.usable_expiry_dates)


@settings(max_examples=200, deadline=None)
@given(lots=st.lists(lot_strategy, max_size=12), expired=lot_strategy)
def test_property_adding_expired_stock_never_adds_usable_quantity(lots, expired):
    expired = dict(expired, expiration_date=day(-1))
    for iid in (1, 2, 3, 4):
        req = RecipeRequirement(iid, "x")
        before = assess_requirement(req, normalize_lots(lots, AS_OF), AS_OF)
        after = assess_requirement(req, normalize_lots(lots + [expired], AS_OF), AS_OF)
        assert math.isclose(before.usable_quantity, after.usable_quantity)
        assert not (before.status != AVAILABLE and after.status == AVAILABLE)


@settings(max_examples=200, deadline=None)
@given(lots=st.lists(lot_strategy, max_size=12))
def test_property_eligible_recipe_never_relies_on_expired_stock(lots):
    r = recipe(1, "R", [1, 2, 3, 4])
    a = assess_recipe(r, normalize_lots(lots, AS_OF), AS_OF)
    for req in a.requirements:
        if req.status == AVAILABLE:
            assert req.usable_quantity > 0
            assert all(x.usable for x in req.usable_lots)
    if a.eligible:
        assert all(
            r.status not in (EXPIRED_ONLY, UNVERIFIED_EXPIRY) for r in a.requirements
        )
