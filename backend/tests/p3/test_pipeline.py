"""
Project 3 M1 + M3 — the whole recommend_from_inventory pipeline, end to end,
with a scripted stand-in for Gemini. Includes the regression the plan asks for:
a model that ignores the prompt's expiry rule cannot get an expired-only recipe
to the user.
"""

import json

import pytest
from fastapi.testclient import TestClient

import api.inventory_recommender as inv
from api.index import app
from api.inventory_recommender import (
    InventoryItem,
    InventoryRecommendResponse,
    recommend_from_inventory,
)
from api.pantry_safety import EXPIRED_ONLY, UNVERIFIED_EXPIRY
from api.recipe_catalogue import default_canonical_data
from tests.p3.helpers import AS_OF, canonical, catalogue, day, recipe

CAT = catalogue()
OMELETTE = recipe(100, "Omelette", [1, 2], CAT)  # Eggs, Butter
MILKSHAKE = recipe(200, "Milkshake", [3], CAT)  # Milk
PANCAKES = recipe(300, "Pancakes", [1, 3, 4], CAT)  # Eggs, Milk, Plain Flour
DATA = canonical(OMELETTE, MILKSHAKE, PANCAKES, cat=CAT)


def item(iid, name, qty=1, expires=None, **kw):
    return InventoryItem(
        ingredient_id=iid, name=name, quantity=qty, expiration_date=expires, **kw
    )


PANTRY = [
    item(1, "Eggs", 6, day(1)),
    item(2, "Butter", 200, None),
    item(3, "Milk", 1, day(-2)),  # expired: Milkshake is expired-only
]


class ScriptedModel:
    """Records prompts and replies with a fixed payload."""

    def __init__(self, payload):
        self.payload = payload
        self.prompts = []

    def __call__(self, prompt):
        self.prompts.append(prompt)
        return (
            self.payload if isinstance(self.payload, str) else json.dumps(self.payload)
        )


def rec(recipe_id, name, **kw):
    out = {
        "recipe_id": recipe_id,
        "recipe_name": name,
        "match_score": 95,
        "ingredients_available": [],
        "ingredients_missing": [],
        "expiring_ingredients_used": [],
        "reason": "Good choice.",
    }
    out.update(kw)
    return out


def run(payload, inventory=PANTRY, n=3, **kw):
    model = ScriptedModel(payload)
    out = recommend_from_inventory(
        inventory, num_recipes=n, as_of_date=AS_OF, generate=model, canonical=DATA, **kw
    )
    return out, model


# --------------------------------------------------
# M1 regression: the model cannot override the gate
# --------------------------------------------------
class TestExpiryGateInPipeline:
    def test_expired_only_recipe_from_the_model_is_never_returned(self):
        out, _ = run(
            {"recommendations": [rec(200, "Milkshake", ingredients_available=["Milk"])]}
        )
        assert [r.recipe_id for r in out.recommendations] == []
        assert out.safety.rejected[0].recipe_id == 200
        assert "unknown_recipe_id" in out.safety.rejected[0].reasons
        assert "expired_only_requirement" in out.safety.rejected[0].reasons

    def test_unsafe_recipe_is_not_even_shown_to_the_model(self):
        _, model = run({"recommendations": []})
        (prompt,) = model.prompts
        assert "ID:200" not in prompt and "Milkshake" not in prompt
        assert "ID:100" in prompt

    def test_prompt_no_longer_bears_the_invariant(self):
        """Delete the NEVER rule from the prompt: the result is still safe."""
        original = inv.build_recommendation_prompt

        def without_rule(*a, **k):
            return original(*a, **k).replace("NEVER", "ALWAYS")

        inv.build_recommendation_prompt = without_rule
        try:
            out, _ = run(
                {"recommendations": [rec(200, "Milkshake"), rec(100, "Omelette")]}
            )
        finally:
            inv.build_recommendation_prompt = original
        assert [r.recipe_id for r in out.recommendations] == [100]

    def test_no_eligible_candidates_skips_the_model_and_says_why(self):
        model = ScriptedModel({"recommendations": [rec(200, "Milkshake")]})
        out = recommend_from_inventory(
            [item(3, "Milk", 1, day(-1))],
            num_recipes=2,
            as_of_date=AS_OF,
            generate=model,
            canonical=canonical(MILKSHAKE, cat=CAT),
        )
        assert model.prompts == []
        assert out.recommendations == []
        assert out.safety.eligible_candidates == 0
        assert "expired" in out.safety.notice

    def test_fewer_results_with_a_notice_rather_than_padding(self):
        out, _ = run(
            {"recommendations": [rec(100, "Omelette"), rec(200, "Milkshake")]}, n=3
        )
        assert len(out.recommendations) == 1
        assert out.safety.requested == 3 and out.safety.returned == 1
        assert "Only 1 of 3" in out.safety.notice

    def test_full_results_have_no_notice(self):
        out, _ = run({"recommendations": [rec(100, "Omelette")]}, n=1)
        assert out.safety.notice is None

    def test_expired_lots_are_reported(self):
        out, _ = run({"recommendations": []})
        (lot,) = out.safety.excluded_lots
        assert (lot.ingredient_id, lot.reason, lot.expiration_date) == (
            3,
            "expired",
            day(-2),
        )

    def test_expiry_today_is_usable_end_to_end(self):
        out, _ = run(
            {"recommendations": [rec(200, "Milkshake")]},
            inventory=[item(3, "Milk", 1, day(0))],
        )
        assert [r.recipe_id for r in out.recommendations] == [200]
        assert out.recommendations[0].evidence[0].expiry_evidence == [day(0)]

    def test_as_of_date_moves_the_boundary(self):
        payload = {"recommendations": [rec(200, "Milkshake")]}
        inventory = [item(3, "Milk", 1, "2026-11-10")]
        on_day, _ = run(payload, inventory=inventory)
        model = ScriptedModel(payload)
        next_day = recommend_from_inventory(
            inventory,
            num_recipes=3,
            as_of_date="2026-11-11",
            generate=model,
            canonical=DATA,
        )
        assert [r.recipe_id for r in on_day.recommendations] == [200]
        assert next_day.recommendations == []

    def test_lot_ids_flow_into_evidence(self):
        out, _ = run(
            {"recommendations": [rec(100, "Omelette")]},
            inventory=[
                item(1, "Eggs", 2, day(5), lot_id="lot-new"),
                item(1, "Eggs", 4, day(-1), lot_id="lot-old"),
                item(2, "Butter", 1),
            ],
        )
        eggs = out.recommendations[0].evidence[0]
        assert [(x.lot_id, x.usable) for x in eggs.lots] == [
            ("lot-new", True),
            ("lot-old", False),
        ]
        assert eggs.usable_quantity == 2 and eggs.excluded_quantity == 4

    def test_every_emitted_recipe_passes_the_gate(self):
        payload = {
            "recommendations": [
                rec(r, n)
                for r, n in ((100, "Omelette"), (200, "Milkshake"), (300, "Pancakes"))
            ]
        }
        out, _ = run(payload)
        for r in out.recommendations:
            assert all(
                e.availability not in (EXPIRED_ONLY, UNVERIFIED_EXPIRY)
                for e in r.evidence
            )
        assert {r.recipe_id for r in out.recommendations} == {
            100
        }  # 200, 300 need the expired milk


# --------------------------------------------------
# M3: grounding and safe degradation
# --------------------------------------------------
class TestGroundingInPipeline:
    def test_hallucination_is_repaired_and_never_shown_as_fact(self):
        out, _ = run(
            {
                "recommendations": [
                    rec(
                        100,
                        "Omelette",
                        ingredients_available=["Eggs", "Butter", "Marzipan"],
                        reason="Eggs, butter and marzipan.",
                    )
                ],
                "overall_reasoning": "Lovely marzipan omelette.",
            }
        )
        (r,) = out.recommendations
        assert r.verification.status == "repaired"
        assert "Marzipan" not in r.ingredients_available
        assert "marzipan" not in r.reason.lower()
        assert "marzipan" not in out.overall_reasoning.lower()

    def test_clean_response_keeps_model_prose(self):
        out, _ = run(
            {
                "recommendations": [
                    rec(
                        100,
                        "Omelette",
                        ingredients_available=["Eggs", "Butter"],
                        expiring_ingredients_used=["Eggs"],
                        reason="Use the eggs.",
                    )
                ],
                "overall_reasoning": "One quick breakfast.",
            },
            n=1,
        )
        assert out.recommendations[0].reason == "Use the eggs."
        assert out.overall_reasoning == "One quick breakfast."

    def test_shopping_suggestions_are_filtered_to_the_catalogue(self):
        out, _ = run(
            {
                "recommendations": [],
                "shopping_suggestions": ["plain flour", "Dragon fruit"],
            }
        )
        assert out.shopping_suggestions == ["Plain Flour"]
        assert out.safety.dropped_shopping_suggestions == ["Dragon fruit"]

    @pytest.mark.parametrize(
        "payload", [[], [1, 2], '"text"', {"recommendations": "lots"}, {}]
    )
    def test_wrong_shapes_degrade_to_an_empty_safe_answer(self, payload):
        out, _ = run(payload if isinstance(payload, str) else payload)
        assert out.recommendations == []
        assert isinstance(out, InventoryRecommendResponse)

    def test_unparseable_reply_still_raises_value_error(self):
        with pytest.raises(ValueError):
            run("this is not json")

    def test_markdown_fenced_json_is_accepted(self):
        fenced = (
            "```json\n"
            + json.dumps({"recommendations": [rec(100, "Omelette")]})
            + "\n```"
        )
        out, _ = run(fenced)
        assert [r.recipe_id for r in out.recommendations] == [100]

    def test_safety_report_names_rule_catalogue_and_date(self):
        out, _ = run({"recommendations": []})
        assert out.safety.rule_version == "expiry-evidence-v1"
        assert out.safety.catalogue_version == "test-catalogue"
        assert out.safety.as_of_date == AS_OF.isoformat()


def test_default_dataset_pipeline_runs_offline():
    data = default_canonical_data()
    first = min(data.recipes.values(), key=lambda r: r.recipe_id)
    inventory = [
        InventoryItem(
            ingredient_id=req.ingredient_id,
            name=req.name,
            quantity=1,
            expiration_date=day(2),
        )
        for req in first.requirements
    ]
    model = ScriptedModel({"recommendations": [rec(first.recipe_id, first.name)]})
    out = recommend_from_inventory(
        inventory, num_recipes=1, as_of_date=AS_OF, generate=model
    )
    (r,) = out.recommendations
    assert r.match_score == 100
    assert all(
        e.availability == "available" and e.verification_status == "verified"
        for e in r.evidence
    )
    assert out.safety.catalogue_version == data.version


# --------------------------------------------------
# HTTP boundary
# --------------------------------------------------
class TestEndpoint:
    @pytest.fixture
    def client(self, monkeypatch):
        monkeypatch.setattr(
            inv,
            "gemini_generate",
            ScriptedModel({"recommendations": [rec(52764, "Garides Saganaki")]}),
        )
        return TestClient(app)

    def body(self, **kw):
        out = {
            "inventory": [
                {
                    "ingredient_id": 1,
                    "name": "Raw King Prawns",
                    "quantity": 500,
                    "unit": "g",
                    "expiration_date": "2026-11-01",
                },
                {"ingredient_id": 2, "name": "Olive Oil", "quantity": 1},
            ],
            "num_recipes": 2,
            "as_of_date": "2026-11-10",
        }
        out.update(kw)
        return out

    def test_endpoint_rejects_the_expired_prawn_recipe(self, client):
        res = client.post("/inventory-recommend", json=self.body())
        assert res.status_code == 200
        data = res.json()
        assert data["recommendations"] == []
        assert data["safety"]["rejected"][0]["recipe_id"] == 52764
        assert data["safety"]["excluded_lots"][0]["reason"] == "expired"

    def test_endpoint_returns_evidence_when_safe(self, client):
        body = self.body()
        body["inventory"][0]["expiration_date"] = "2026-11-12"
        data = client.post("/inventory-recommend", json=body).json()
        (r,) = data["recommendations"]
        assert r["recipe_id"] == 52764
        prawns = r["evidence"][0]
        assert prawns["ingredient_name"] == "Raw King Prawns"
        assert prawns["availability"] == "available"
        assert prawns["expiring_soon"] is True
        assert r["verification"]["status"] == "verified"

    @pytest.mark.parametrize("bad", ["yesterday", "2026-02-30", 12])
    def test_invalid_as_of_date_is_422(self, client, bad):
        assert (
            client.post(
                "/inventory-recommend", json=self.body(as_of_date=bad)
            ).status_code
            == 422
        )

    @pytest.mark.parametrize("qty", [0, -5])
    def test_non_positive_quantity_is_422(self, client, qty):
        body = self.body()
        body["inventory"][1]["quantity"] = qty
        assert client.post("/inventory-recommend", json=body).status_code == 422

    def test_as_of_date_is_optional(self, client):
        body = self.body()
        del body["as_of_date"]
        res = client.post("/inventory-recommend", json=body)
        assert res.status_code == 200
        assert len(res.json()["safety"]["as_of_date"]) == 10
