import { NextResponse } from "next/server";
import { z } from "zod";

import {
  callRecommender,
  DEFAULT_NUM_RECIPES,
  recommenderConfig,
  RecommenderError,
  toRecommendationItems,
  type InventoryRow,
} from "@/lib/inventory-recommend/gateway";
import { asOfDate } from "@/lib/receipt-shopping/asOfDate";
import { DataAccessError } from "@/lib/receipt-shopping/data";
import { errorResponse, parseBody } from "@/lib/receipt-shopping/http";
import { createClient } from "@/utils/supabase/server";

const Body = z.strictObject({
  preferences: z.string().max(4096).optional(),
  num_recipes: z.number().int().min(1).max(10).optional(),
});

/**
 * POST /api/inventory/recommend — P3 (M1 + M3) gateway to the Gemini inventory
 * recommender, behind the backend's deterministic expiry gate and verifier.
 *
 * Same shape as the P2 receipt gateway: the browser sends only preferences and a
 * count; the server reads the caller's *full* inventory and supplies the
 * reference date by the shared rule (`asOfDate`). The answer is passed on only
 * if it carries the P3 safety report for that date — a backend answering
 * without the gate is treated as unavailable, not trusted.
 *
 * Body (optional): { preferences?: string, num_recipes?: 1..10 }
 * 200 InventoryRecommendResponse · 400 bad body / empty inventory · 401 no session
 * 500 database error · 502 recommender down or answered outside the contract
 */
export async function POST(req: Request) {
  const supabase = await createClient();
  const {
    data: { user },
    error: authError,
  } = await supabase.auth.getUser();
  if (authError || !user) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  const body = await parseBody(req, Body, { allowEmpty: true });
  if (!body.ok) return body.response;

  try {
    const as_of_date = asOfDate();

    const { data: rows, error } = await supabase
      .from("user_inventory")
      .select("id, ingredient_id, quantity, unit, expiration_date")
      .eq("user_id", user.id);
    if (error) throw new DataAccessError("Failed to read the inventory", error);
    const inventoryRows = (rows ?? []) as InventoryRow[];

    const ids = [...new Set(inventoryRows.map((r) => Number(r.ingredient_id)))];
    const names = new Map<number, string>();
    if (ids.length > 0) {
      const { data: ingredients, error: ingError } = await supabase
        .from("Ingredient")
        .select("id, name")
        .in("id", ids);
      if (ingError) throw new DataAccessError("Failed to read ingredient names", ingError);
      for (const ing of (ingredients ?? []) as { id: number; name: string }[]) {
        names.set(Number(ing.id), ing.name);
      }
    }

    const inventory = toRecommendationItems(inventoryRows, names);
    if (inventory.length === 0) {
      return NextResponse.json({ error: "Inventory is empty" }, { status: 400 });
    }

    const answer = await callRecommender(
      {
        inventory,
        preferences: body.value.preferences,
        num_recipes: body.value.num_recipes ?? DEFAULT_NUM_RECIPES,
        as_of_date,
      },
      recommenderConfig()
    );
    return NextResponse.json(answer);
  } catch (err) {
    if (err instanceof RecommenderError) {
      console.error("POST /api/inventory/recommend:", err.message);
      return NextResponse.json({ error: "Recommendation service unavailable" }, { status: 502 });
    }
    return errorResponse(err, "POST /api/inventory/recommend");
  }
}
