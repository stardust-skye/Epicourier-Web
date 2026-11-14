/**
 * P3 (M1 + M3): pure helpers for POST /api/inventory/recommend.
 *
 * Everything here is pure except `callRecommender`, which takes `fetch` as a
 * parameter so tests can stand in for the Python service.
 */

import type {
  InventoryItemForRecommendation,
  InventoryRecommendRequest,
  InventoryRecommendResponse,
} from "@/types/data";

export const DEFAULT_NUM_RECIPES = 5;

export class RecommenderError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "RecommenderError";
  }
}

export interface InventoryRow {
  id: string;
  ingredient_id: number;
  quantity: number | string | null;
  unit: string | null;
  expiration_date: string | null;
}

export interface RecommenderConfig {
  baseUrl: string;
  timeoutMs: number;
}

export function recommenderConfig(env: NodeJS.ProcessEnv = process.env): RecommenderConfig {
  return {
    baseUrl: (env.BACKEND_URL || "http://localhost:8000").replace(/\/$/, ""),
    timeoutMs: Number(env.INVENTORY_RECOMMEND_TIMEOUT_MS) || 60000,
  };
}

/**
 * Rows → request items. A row with no positive, finite quantity holds nothing to
 * cook with and would make the backend reject the whole request, so it is left
 * out. Everything else — expired rows included — is sent: the backend must see
 * expired stock in order to refuse recipes that depend on it.
 */
export function toRecommendationItems(
  rows: InventoryRow[],
  names: Map<number, string>
): InventoryItemForRecommendation[] {
  const items: InventoryItemForRecommendation[] = [];
  for (const row of rows) {
    const quantity = Number(row.quantity);
    if (row.quantity === null || !Number.isFinite(quantity) || quantity <= 0) continue;
    const ingredientId = Number(row.ingredient_id);
    items.push({
      ingredient_id: ingredientId,
      name: names.get(ingredientId) ?? `Ingredient #${ingredientId}`,
      quantity,
      unit: row.unit,
      expiration_date: row.expiration_date,
      lot_id: String(row.id),
    });
  }
  return items;
}

/** The minimum the UI relies on, and proof the P3 gate ran for this date. */
export function isGatedResponse(body: unknown, asOf: string): body is InventoryRecommendResponse {
  const b = body as InventoryRecommendResponse | null;
  return (
    !!b &&
    typeof b === "object" &&
    Array.isArray(b.recommendations) &&
    Array.isArray(b.shopping_suggestions) &&
    typeof b.overall_reasoning === "string" &&
    !!b.safety &&
    b.safety.as_of_date === asOf &&
    b.recommendations.every((r) => Array.isArray(r.evidence) && r.evidence.length > 0)
  );
}

/** Sends the request; accepts only a gated answer for the same date. */
export async function callRecommender(
  request: InventoryRecommendRequest & { as_of_date: string },
  config: RecommenderConfig,
  fetchImpl: typeof fetch = fetch
): Promise<InventoryRecommendResponse> {
  let res: Response;
  try {
    res = await fetchImpl(`${config.baseUrl}/inventory-recommend`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(request),
      signal: AbortSignal.timeout(config.timeoutMs),
    });
  } catch (err) {
    throw new RecommenderError(`Recommender unreachable: ${(err as Error).message}`);
  }
  if (!res.ok) throw new RecommenderError(`Recommender answered ${res.status}`);

  const answer = (await res.json().catch(() => null)) as unknown;
  if (!isGatedResponse(answer, request.as_of_date)) {
    throw new RecommenderError("Recommender response has no P3 safety report for this date");
  }
  return answer;
}
