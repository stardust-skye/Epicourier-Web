/**
 * @jest-environment jsdom
 *
 * P3 (M1 + M3): the recommendation modal renders server evidence and the safety
 * report. A model-written ingredient that the evidence does not support must
 * never appear as a pantry fact.
 */

import { fireEvent, render, screen, within } from "@testing-library/react";
import "@testing-library/jest-dom";

import { RecipeRecommendationModal } from "@/components/inventory/RecipeRecommendationModal";
import type {
  IngredientEvidence,
  InventoryRecipeRecommendation,
  InventoryRecommendResponse,
} from "@/types/data";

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

const VERIFIED: InventoryRecipeRecommendation = {
  recipe_id: 1,
  recipe_name: "Omelette",
  match_score: 77,
  ingredients_available: ["Eggs", "Butter"],
  ingredients_missing: ["Milk"],
  expiring_ingredients_used: ["Eggs"],
  reason: "Uses your eggs before they go off.",
  evidence: [
    ev(1, "Eggs", "available", {
      usable_quantity: 6,
      unit: "pcs",
      expiry_evidence: ["2026-11-11"],
      expiring_soon: true,
      excluded_quantity: 4,
    }),
    ev(2, "Butter", "available"),
    ev(3, "Milk", "missing"),
  ],
  verification: { status: "verified", reason_source: "model", issues: [] },
};

const REPAIRED: InventoryRecipeRecommendation = {
  recipe_id: 2,
  recipe_name: "Pancakes",
  match_score: 33,
  // What the model claimed — "Marzipan" is a hallucination the server caught.
  ingredients_available: ["Marzipan", "Flour"],
  ingredients_missing: [],
  expiring_ingredients_used: [],
  reason: "Uses 1 of 3 ingredients you have. Still needed: Eggs, Milk.",
  evidence: [ev(4, "Flour", "available"), ev(1, "Eggs", "missing"), ev(3, "Milk", "missing")],
  verification: {
    status: "repaired",
    reason_source: "canonical",
    issues: [
      {
        code: "ingredient_not_in_recipe",
        field: "ingredients_available",
        detail: "'Marzipan' does not resolve to an ingredient of recipe 2",
        value: "Marzipan",
      },
    ],
  },
};

const RESPONSE: InventoryRecommendResponse = {
  recommendations: [VERIFIED, REPAIRED],
  shopping_suggestions: ["Milk"],
  overall_reasoning: "Recommended from verified pantry evidence: Omelette, Pancakes.",
  safety: {
    rule_version: "expiry-evidence-v1",
    as_of_date: "2026-11-10",
    catalogue_version: "dataset-sha256:test",
    requested: 3,
    returned: 2,
    eligible_candidates: 40,
    ineligible_candidates: 2,
    excluded_lots: [
      {
        lot_id: "x",
        ingredient_id: 5,
        name: "Cream",
        expiration_date: "2026-11-08",
        reason: "expired",
      },
    ],
    rejected: [{ recipe_id: 9, recipe_name: "Milkshake", reasons: ["expired_only_requirement"] }],
    dropped_shopping_suggestions: [],
    notice: "Only 2 of 3 requested recipes passed the food-safety and evidence checks.",
  },
};

function renderModal(recommendations: InventoryRecommendResponse | null = RESPONSE) {
  return render(
    <RecipeRecommendationModal
      isOpen
      onClose={jest.fn()}
      recommendations={recommendations}
      isLoading={false}
    />
  );
}

function card(name: string) {
  const title = screen.getByText(name);
  return title.closest("[class*='overflow-hidden']") as HTMLElement;
}

function expand(name: string) {
  const btn = screen.getAllByRole("button").find((b) => b.textContent?.includes(name))!;
  fireEvent.click(btn);
}

describe("safety panel (M1)", () => {
  it("states the date the expiry rule was applied on", () => {
    renderModal();
    expect(screen.getByTestId("safety-panel")).toHaveTextContent("as of 2026-11-10");
  });

  it("explains why fewer recipes came back than were asked for", () => {
    renderModal();
    expect(screen.getByTestId("safety-notice")).toHaveTextContent("Only 2 of 3");
  });

  it("lists expired stock that was not counted", () => {
    renderModal();
    expect(screen.getByTestId("excluded-lots")).toHaveTextContent("Cream (expired 2026-11-08)");
  });

  it("lists the AI suggestions that were withheld, in words", () => {
    renderModal();
    expect(screen.getByTestId("withheld-suggestions")).toHaveTextContent(
      "Milkshake — needs an ingredient you only have expired"
    );
  });

  it("shows an all-clear when nothing was excluded", () => {
    renderModal({
      ...RESPONSE,
      safety: {
        ...RESPONSE.safety!,
        notice: null,
        excluded_lots: [],
        rejected: [],
      },
    });
    expect(screen.getByTestId("safety-panel")).toHaveTextContent(/no expired stock was relied on/i);
  });

  it("is absent for a pre-P3 response", () => {
    renderModal({ ...RESPONSE, safety: undefined });
    expect(screen.queryByTestId("safety-panel")).not.toBeInTheDocument();
  });
});

describe("verification badges and evidence (M3)", () => {
  it("marks a verified recipe as Verified and a repaired one as Corrected", () => {
    renderModal();
    expect(within(card("Omelette")).getByTestId("verification-badge")).toHaveTextContent(
      "Verified"
    );
    expect(within(card("Pancakes")).getByTestId("verification-badge")).toHaveTextContent(
      "Corrected"
    );
  });

  it("never shows a hallucinated ingredient as something you have", () => {
    renderModal();
    expand("Pancakes");
    const pancakes = card("Pancakes");
    expect(within(pancakes).getByText(/You Have \(1\)/)).toBeInTheDocument();
    const haveSection = within(pancakes).getByText(/You Have/).parentElement!;
    expect(haveSection).not.toHaveTextContent("Marzipan");
    expect(haveSection).toHaveTextContent("Flour");
  });

  it("lists what the server corrected", () => {
    renderModal();
    expand("Pancakes");
    expect(screen.getByTestId("verification-issues")).toHaveTextContent(
      "'Marzipan' does not resolve to an ingredient of recipe 2"
    );
    expect(screen.getByTestId("verification-issues")).toHaveTextContent(
      "the AI's explanation was replaced"
    );
  });

  it("shows quantity, expiry date and uncounted expired stock per ingredient", () => {
    renderModal();
    expand("Omelette");
    const omelette = card("Omelette");
    expect(omelette).toHaveTextContent("6 pcs · use by 2026-11-11");
    expect(omelette).toHaveTextContent("(+4 expired, not counted)");
  });

  it("computes coverage from evidence", () => {
    renderModal();
    expect(card("Pancakes")).toHaveTextContent("1 of 3");
  });

  it("takes the expiring banner from evidence, not the model", () => {
    renderModal();
    expect(card("Omelette")).toHaveTextContent("Uses 1 expiring ingredient: Eggs");
    expect(card("Pancakes")).not.toHaveTextContent(/expiring ingredient/);
  });

  it("adds the evidence-backed missing list to the shopping list", () => {
    const onAdd = jest.fn();
    render(
      <RecipeRecommendationModal
        isOpen
        onClose={jest.fn()}
        recommendations={RESPONSE}
        isLoading={false}
        onAddToShoppingList={onAdd}
      />
    );
    expand("Pancakes");
    fireEvent.click(screen.getByRole("button", { name: /Add 2 Missing to List/ }));
    expect(onAdd).toHaveBeenCalledWith(["Eggs", "Milk"]);
  });

  it("shows no badge for a recommendation without evidence", () => {
    renderModal({
      recommendations: [
        { ...VERIFIED, evidence: undefined, verification: undefined, recipe_name: "Legacy" },
      ],
      shopping_suggestions: [],
      overall_reasoning: "",
    });
    expect(within(card("Legacy")).queryByTestId("verification-badge")).not.toBeInTheDocument();
  });

  it("shows an empty list with the reason when every suggestion was withheld", () => {
    renderModal({
      ...RESPONSE,
      recommendations: [],
      safety: { ...RESPONSE.safety!, returned: 0, notice: "No recipe can be recommended." },
    });
    expect(screen.getByText("0 recipes")).toBeInTheDocument();
    expect(screen.getByTestId("safety-notice")).toHaveTextContent("No recipe can be recommended.");
  });
});
