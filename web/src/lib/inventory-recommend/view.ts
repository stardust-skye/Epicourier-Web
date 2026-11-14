/**
 * P3 (M3): what the recommendation modal shows, derived from server evidence.
 *
 * When a recommendation carries `evidence`, every ingredient list and safety
 * badge comes from it — never from the model-written string arrays. Older
 * responses without evidence fall back to those arrays, unmarked as verified.
 */

import type {
  ExcludedLot,
  IngredientEvidence,
  InventoryRecipeRecommendation,
  VerificationIssue,
} from "@/types/data";

export interface IngredientChip {
  name: string;
  /** e.g. "6 pcs · use by 2026-11-12" — absent for legacy responses. */
  detail?: string;
  expiringSoon: boolean;
  /** Quantity held only in expired/undatable lots, shown as "not counted". */
  excludedQuantity: number;
}

export interface RecommendationView {
  hasEvidence: boolean;
  available: IngredientChip[];
  missing: IngredientChip[];
  expiring: string[];
  /** "verified" | "repaired" from the server, or null when there is no evidence. */
  verification: "verified" | "repaired" | null;
  issues: VerificationIssue[];
  reasonIsCanonical: boolean;
}

function formatQuantity(e: IngredientEvidence): string | undefined {
  if (e.usable_quantity === null || e.usable_quantity <= 0) return undefined;
  const q = Number.isInteger(e.usable_quantity)
    ? String(e.usable_quantity)
    : e.usable_quantity.toFixed(2).replace(/\.?0+$/, "");
  return e.unit ? `${q} ${e.unit}` : q;
}

function chip(e: IngredientEvidence): IngredientChip {
  const parts: string[] = [];
  const qty = formatQuantity(e);
  if (qty) parts.push(qty);
  if (e.expiry_evidence.length > 0) parts.push(`use by ${e.expiry_evidence[0]}`);
  return {
    name: e.ingredient_name,
    detail: parts.length ? parts.join(" · ") : undefined,
    expiringSoon: e.expiring_soon,
    excludedQuantity: e.excluded_quantity,
  };
}

function legacy(name: string, expiring: Set<string>): IngredientChip {
  return { name, expiringSoon: expiring.has(name), excludedQuantity: 0 };
}

export function recommendationView(recipe: InventoryRecipeRecommendation): RecommendationView {
  const evidence = recipe.evidence ?? [];
  if (evidence.length === 0) {
    const expiring = new Set(recipe.expiring_ingredients_used);
    return {
      hasEvidence: false,
      available: recipe.ingredients_available.map((n) => legacy(n, expiring)),
      missing: recipe.ingredients_missing.map((n) => legacy(n, expiring)),
      expiring: recipe.expiring_ingredients_used,
      verification: null,
      issues: [],
      reasonIsCanonical: false,
    };
  }
  return {
    hasEvidence: true,
    available: evidence.filter((e) => e.availability === "available").map(chip),
    missing: evidence
      .filter((e) => e.availability === "missing" || e.availability === "insufficient")
      .map(chip),
    expiring: evidence.filter((e) => e.expiring_soon).map((e) => e.ingredient_name),
    verification: recipe.verification?.status ?? null,
    issues: recipe.verification?.issues ?? [],
    reasonIsCanonical: recipe.verification?.reason_source === "canonical",
  };
}

const REJECTION_TEXT: Record<string, string> = {
  expired_only_requirement: "needs an ingredient you only have expired",
  invalid_expiry_date: "needs an ingredient whose expiry date is unreadable",
  unknown_recipe_id: "is not a recipe the assistant was offered",
  duplicate_recipe: "was suggested twice",
  exceeds_requested_count: "was beyond the number requested",
  malformed_recommendation: "was not a well-formed suggestion",
  malformed_response: "the assistant's answer was not in the expected format",
};

/** One readable line for a withheld suggestion. */
export function describeRejection(name: string | null, reasons: string[]): string {
  const why = reasons.map((r) => REJECTION_TEXT[r] ?? r.replace(/_/g, " ")).join("; ");
  return name ? `${name} — ${why}` : `A suggestion — ${why}`;
}

const EXCLUSION_TEXT: Record<ExcludedLot["reason"], string> = {
  expired: "expired",
  invalid_date: "expiry date unreadable",
  invalid_quantity: "no usable quantity",
};

/** One readable line for an inventory row the gate did not count. */
export function describeExclusion(lot: ExcludedLot): string {
  const when = lot.reason === "expired" && lot.expiration_date ? ` ${lot.expiration_date}` : "";
  return `${lot.name} (${EXCLUSION_TEXT[lot.reason]}${when})`;
}
