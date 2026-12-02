import { createClient } from "@/utils/supabase/server";
import { NextRequest, NextResponse } from "next/server";
import {
  hasLocalDemoSession,
  isLocalDemoMode,
  LOCAL_DEMO_COOKIE,
} from "@/lib/local-demo-auth";
import { createLocalDemoId, updateLocalDemoData } from "@/lib/local-demo-data";

interface RouteParams {
  params: Promise<{ id: string }>;
}

/**
 * POST /api/shopping-lists/[id]/items
 * Add an item to a shopping list
 */
export async function POST(request: NextRequest, { params }: RouteParams) {
  const { id: listId } = await params;

  if (isLocalDemoMode()) {
    if (!hasLocalDemoSession(request.cookies.get(LOCAL_DEMO_COOKIE)?.value)) {
      return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
    }

    try {
      const body = await request.json();
      const { item_name, ingredient_id, quantity, unit, category, notes } = body;
      if (typeof item_name !== "string" || item_name.trim().length === 0) {
        return NextResponse.json({ error: "Item name is required" }, { status: 400 });
      }

      const now = new Date().toISOString();
      const item = {
        id: createLocalDemoId(),
        shopping_list_id: listId,
        ingredient_id: typeof ingredient_id === "number" ? ingredient_id : null,
        item_name: item_name.trim(),
        quantity: typeof quantity === "number" && quantity > 0 ? quantity : 1,
        unit: typeof unit === "string" && unit.trim() ? unit.trim() : null,
        category: typeof category === "string" && category.trim() ? category.trim() : "Other",
        is_checked: false,
        position: 0,
        notes: typeof notes === "string" && notes.trim() ? notes.trim() : null,
        created_at: now,
      };

      let listFound = false;
      updateLocalDemoData((data) => {
        const list = data.shoppingLists.find((shoppingList) => shoppingList.id === listId);
        if (!list) return;
        listFound = true;
        item.position =
          Math.max(
            -1,
            ...data.shoppingListItems
              .filter((shoppingItem) => shoppingItem.shopping_list_id === listId)
              .map((shoppingItem) => shoppingItem.position)
          ) + 1;
        data.shoppingListItems.push(item);
        list.updated_at = now;
      });

      if (!listFound) {
        return NextResponse.json({ error: "Shopping list not found" }, { status: 404 });
      }

      return NextResponse.json(
        {
          ...item,
          Ingredient: item.ingredient_id === 1 ? { id: 1, name: "Rice", unit: "kg" } : null,
        },
        { status: 201 }
      );
    } catch {
      return NextResponse.json({ error: "Invalid request body" }, { status: 400 });
    }
  }

  const supabase = await createClient();
  // Check authentication
  const {
    data: { user },
    error: authError,
  } = await supabase.auth.getUser();

  if (authError || !user) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  // Verify ownership of the list
  const { data: list, error: listError } = await supabase
    .from("shopping_lists")
    .select("id")
    .eq("id", listId)
    .eq("user_id", user.id)
    .single();

  if (listError || !list) {
    return NextResponse.json({ error: "Shopping list not found" }, { status: 404 });
  }

  try {
    const body = await request.json();
    const { item_name, ingredient_id, quantity, unit, category, notes } = body;

    if (!item_name || typeof item_name !== "string" || item_name.trim().length === 0) {
      return NextResponse.json({ error: "Item name is required" }, { status: 400 });
    }

    const trimmedName = item_name.trim();

    // Try to find a matching ingredient if ingredient_id is not provided
    let resolvedIngredientId = ingredient_id || null;
    let resolvedUnit = unit?.trim() || null;
    const resolvedCategory = category?.trim() || "Other";

    if (!resolvedIngredientId) {
      // Search for ingredient by name (case-insensitive)
      const { data: matchedIngredient } = await supabase
        .from("Ingredient")
        .select("id, name, unit")
        .ilike("name", trimmedName)
        .limit(1)
        .single();

      if (matchedIngredient) {
        resolvedIngredientId = matchedIngredient.id;
        // Use ingredient's unit if not specified
        if (!resolvedUnit && matchedIngredient.unit) {
          resolvedUnit = matchedIngredient.unit;
        }
      }
    }

    // Get the current max position
    const { data: maxPositionResult } = await supabase
      .from("shopping_list_items")
      .select("position")
      .eq("shopping_list_id", listId)
      .order("position", { ascending: false })
      .limit(1)
      .single();

    const newPosition = (maxPositionResult?.position ?? -1) + 1;

    // Create the item
    const { data: newItem, error } = await supabase
      .from("shopping_list_items")
      .insert({
        shopping_list_id: listId,
        item_name: trimmedName,
        ingredient_id: resolvedIngredientId,
        quantity: quantity || 1,
        unit: resolvedUnit,
        category: resolvedCategory,
        notes: notes?.trim() || null,
        position: newPosition,
        is_checked: false,
      })
      .select(
        `
        *,
        Ingredient:ingredient_id (
          id,
          name,
          unit
        )
      `
      )
      .single();

    if (error) {
      console.error("Error creating shopping list item:", error);
      return NextResponse.json({ error: "Failed to create item" }, { status: 500 });
    }

    // Update the list's updated_at timestamp
    await supabase
      .from("shopping_lists")
      .update({ updated_at: new Date().toISOString() })
      .eq("id", listId);

    return NextResponse.json(newItem, { status: 201 });
  } catch {
    return NextResponse.json({ error: "Invalid request body" }, { status: 400 });
  }
}
