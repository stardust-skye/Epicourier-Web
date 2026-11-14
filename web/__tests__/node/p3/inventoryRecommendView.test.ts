/**
 * @jest-environment node
 *
 * P3 (M3): the modal's view model. Lists and badges must come from server
 * evidence, never from the model-written string arrays, whenever evidence exists.
 */

import {
  describeExclusion,
  describeRejection,
  recommendationView,
} from "@/lib/inventory-recommend/view";
import type { IngredientEvidence, InventoryRecipeRecommendation } from "@/types/data";

function ev(
  id: number,
  name: string,
  availability: IngredientEvidence["availability"],
  extra: Partial<IngredientEvidence> = {}
): IngredientEvidence {
  return {
    ingredient_id: id,
    ingredient_name: name,
    availability,
    usable_quantity: availability === "available" ? 1 : 0,
    unit: null,
    expiry_evidence: [],
    expiring_soon: false,
    excluded_quantity: 0,
    lots: [],
    verification_status: "verified",
    ...extra,
  };
}

const MODEL_SAID: InventoryRecipeRecommendation = {
  recipe_id: 1,
  recipe_name: "Omelette",
  match_score: 99,
  ingredients_available: ["Eggs", "Marzipan", "Milk"],
  ingredients_missing: [],
  expiring_ingredients_used: ["Butter"],
  reason: "x",
};

describe("recommendationView with evidence", () => {
  const recipe: InventoryRecipeRecommendation = {
    ...MODEL_SAID,
    evidence: [
      ev(1, "Eggs", "available", {
        usable_quantity: 6,
        unit: "pcs",
        expiry_evidence: ["2026-11-11", "2026-11-20"],
        expiring_soon: true,
        excluded_quantity: 2,
      }),
      ev(2, "Butter", "available", { usable_quantity: 0.25, unit: "kg" }),
      ev(3, "Milk", "missing"),
      ev(4, "Flour", "insufficient", { usable_quantity: 0.5, unit: "kg" }),
    ],
    verification: {
      status: "repaired",
      reason_source: "canonical",
      issues: [
        { code: "ingredient_not_in_recipe", field: "ingredients_available", detail: "Marzipan" },
      ],
    },
  };
  const view = recommendationView(recipe);

  it("takes the available list from evidence, ignoring the model's list", () => {
    expect(view.available.map((c) => c.name)).toEqual(["Eggs", "Butter"]);
    expect(view.available.map((c) => c.name)).not.toContain("Marzipan");
    expect(view.available.map((c) => c.name)).not.toContain("Milk");
  });

  it("counts insufficient as missing", () => {
    expect(view.missing.map((c) => c.name)).toEqual(["Milk", "Flour"]);
  });

  it("takes expiring items from evidence", () => {
    expect(view.expiring).toEqual(["Eggs"]);
  });

  it("formats quantity, unit and earliest usable expiry", () => {
    expect(view.available[0].detail).toBe("6 pcs · use by 2026-11-11");
    expect(view.available[1].detail).toBe("0.25 kg");
    expect(view.missing[0].detail).toBeUndefined();
  });

  it("carries the quantity held only in expired lots", () => {
    expect(view.available[0].excludedQuantity).toBe(2);
  });

  it("exposes the verification outcome", () => {
    expect(view.hasEvidence).toBe(true);
    expect(view.verification).toBe("repaired");
    expect(view.issues).toHaveLength(1);
    expect(view.reasonIsCanonical).toBe(true);
  });

  it("omits a quantity when usable lots use mixed units", () => {
    const v = recommendationView({
      ...MODEL_SAID,
      evidence: [ev(1, "Eggs", "available", { usable_quantity: null, unit: null })],
    });
    expect(v.available[0].detail).toBeUndefined();
  });
});

describe("recommendationView without evidence (pre-P3 response)", () => {
  const view = recommendationView(MODEL_SAID);

  it("falls back to the model's lists, unmarked", () => {
    expect(view.hasEvidence).toBe(false);
    expect(view.verification).toBeNull();
    expect(view.available.map((c) => c.name)).toEqual(["Eggs", "Marzipan", "Milk"]);
    expect(view.expiring).toEqual(["Butter"]);
  });
});

describe("describeRejection / describeExclusion", () => {
  it("explains an expired-only rejection in words", () => {
    expect(describeRejection("Milkshake", ["expired_only_requirement"])).toBe(
      "Milkshake — needs an ingredient you only have expired"
    );
  });

  it("joins several reasons and keeps unknown codes readable", () => {
    expect(describeRejection(null, ["unknown_recipe_id", "some_new_code"])).toBe(
      "A suggestion — is not a recipe the assistant was offered; some new code"
    );
  });

  it("names the expiry date of an expired lot", () => {
    expect(
      describeExclusion({
        lot_id: "a",
        ingredient_id: 3,
        name: "Milk",
        expiration_date: "2026-11-08",
        reason: "expired",
      })
    ).toBe("Milk (expired 2026-11-08)");
  });

  it("describes an unreadable date", () => {
    expect(
      describeExclusion({
        lot_id: null,
        ingredient_id: 3,
        name: "Milk",
        expiration_date: "soon",
        reason: "invalid_date",
      })
    ).toBe("Milk (expiry date unreadable)");
  });
});
