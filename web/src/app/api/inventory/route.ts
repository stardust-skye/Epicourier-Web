import { createClient } from "@/utils/supabase/server";
import { NextRequest, NextResponse } from "next/server";
import type {
  CreateInventoryItemRequest,
  InventoryLocation,
  InventoryItemWithDetails,
  InventorySummary,
} from "@/types/data";
import { asOfDate } from "@/lib/receipt-shopping/asOfDate";
import { addCalendarDays, calculateExpirationStatus } from "@/utils/inventory/expiration";
import {
  hasLocalDemoSession,
  isLocalDemoMode,
  LOCAL_DEMO_COOKIE,
} from "@/lib/local-demo-auth";
import { readLocalDemoData } from "@/lib/local-demo-data";

/**
 * GET /api/inventory
 * Get all inventory items for the authenticated user.
 */
export async function GET(request: NextRequest) {
  if (isLocalDemoMode()) {
    if (!hasLocalDemoSession(request.cookies.get(LOCAL_DEMO_COOKIE)?.value)) {
      return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
    }

    const { inventory } = readLocalDemoData();
    const { searchParams } = new URL(request.url);
    const location = searchParams.get("location");
    const search = searchParams.get("search")?.trim().toLowerCase();
    const items = inventory
      .filter((item) => !location || item.location === location)
      .filter((item) => !search || item.ingredient.name.toLowerCase().includes(search))
      .map((item) => ({
        ...item,
        lots: [...item.lots],
        expiration_status: "unknown" as const,
        days_until_expiration: null,
        is_low_stock: item.min_quantity !== null && item.quantity <= item.min_quantity,
      }));

    const summary: InventorySummary = {
      total_items: items.length,
      expiring_soon: 0,
      expired: 0,
      low_stock: items.filter((item) => item.is_low_stock).length,
      by_location: {
        pantry: items.filter((item) => item.location === "pantry").length,
        fridge: items.filter((item) => item.location === "fridge").length,
        freezer: items.filter((item) => item.location === "freezer").length,
        other: items.filter((item) => item.location === "other").length,
      },
    };

    return NextResponse.json({ items, summary });
  }

  const supabase = await createClient();

  const {
    data: { user },
    error: authError,
  } = await supabase.auth.getUser();

  if (authError || !user) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  const { searchParams } = new URL(request.url);
  const location = searchParams.get("location") as InventoryLocation | null;
  const expiringWithin = searchParams.get("expiring_within");
  const search = searchParams.get("search");

  // Cast temporarily because the generated Supabase types may not
  // include the new inventory_lots table yet.
  const db = supabase as any;

  let query = db
    .from("user_inventory")
    .select(`
      *,
      ingredient:Ingredient (
        id,
        name
      ),
      lots:inventory_lots (
        id,
        inventory_id,
        quantity,
        expiration_date,
        source,
        created_at,
        updated_at
      )
    `)
    .eq("user_id", user.id)
    .order("expiration_date", { ascending: true, nullsFirst: false });

  if (location) {
    query = query.eq("location", location);
  }

  if (expiringWithin) {
    const days = parseInt(expiringWithin, 10);

    if (!isNaN(days)) {
      const today = asOfDate();
      query = query.lte("expiration_date", addCalendarDays(today, days));
      query = query.gte("expiration_date", today);
    }
  }

  const { data: items, error } = await query;

  if (error) {
    console.error("Error fetching inventory:", error);
    return NextResponse.json(
      { error: "Failed to fetch inventory" },
      { status: 500 }
    );
  }

  let filteredItems = items || [];

  if (search && search.trim()) {
    const searchLower = search.toLowerCase().trim();

    filteredItems = filteredItems.filter((item: any) =>
      item.ingredient?.name?.toLowerCase().includes(searchLower)
    );
  }

  const itemsWithDetails: InventoryItemWithDetails[] = filteredItems.map(
    (item: any) => {
      const { status, daysUntil } = calculateExpirationStatus(
        item.expiration_date
      );

      const lots = [...(item.lots || [])].sort((a: any, b: any) => {
        if (!a.expiration_date && !b.expiration_date) return 0;
        if (!a.expiration_date) return 1;
        if (!b.expiration_date) return -1;

        const dateComparison = a.expiration_date.localeCompare(
          b.expiration_date
        );

        if (dateComparison !== 0) return dateComparison;

        const createdComparison = a.created_at.localeCompare(b.created_at);

        if (createdComparison !== 0) return createdComparison;

        return a.id.localeCompare(b.id);
      });

      return {
        id: item.id,
        user_id: item.user_id,
        ingredient_id: item.ingredient_id,
        quantity: item.quantity,
        unit: item.unit,
        location: item.location,
        expiration_date: item.expiration_date,
        min_quantity: item.min_quantity,
        notes: item.notes,
        created_at: item.created_at,
        updated_at: item.updated_at,
        ingredient: item.ingredient,
        lots,
        expiration_status: status,
        days_until_expiration: daysUntil,
        is_low_stock:
          item.min_quantity !== null &&
          item.quantity <= item.min_quantity,
      };
    }
  );

  const summary: InventorySummary = {
    total_items: itemsWithDetails.length,
    expiring_soon: itemsWithDetails.filter(
      (item) =>
        item.expiration_status === "warning" ||
        item.expiration_status === "critical"
    ).length,
    expired: itemsWithDetails.filter(
      (item) => item.expiration_status === "expired"
    ).length,
    low_stock: itemsWithDetails.filter((item) => item.is_low_stock).length,
    by_location: {
      pantry: itemsWithDetails.filter((item) => item.location === "pantry").length,
      fridge: itemsWithDetails.filter((item) => item.location === "fridge").length,
      freezer: itemsWithDetails.filter((item) => item.location === "freezer").length,
      other: itemsWithDetails.filter((item) => item.location === "other").length,
    },
  };

  return NextResponse.json({ items: itemsWithDetails, summary });
}

/**
 * POST /api/inventory
 * Add inventory and create a separate lot.
 */
export async function POST(request: NextRequest) {
  const supabase = await createClient();

  const {
    data: { user },
    error: authError,
  } = await supabase.auth.getUser();

  if (authError || !user) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  let body: CreateInventoryItemRequest;

  try {
    body = await request.json();
  } catch {
    return NextResponse.json(
      { error: "Invalid request body" },
      { status: 400 }
    );
  }

  const {
    ingredient_id,
    quantity,
    unit,
    location,
    expiration_date,
    min_quantity,
    notes,
  } = body;

  if (
    typeof ingredient_id !== "number" ||
    !Number.isInteger(ingredient_id) ||
    ingredient_id <= 0
  ) {
    return NextResponse.json(
      { error: "ingredient_id is required" },
      { status: 400 }
    );
  }

  if (
    typeof quantity !== "number" ||
    !Number.isFinite(quantity) ||
    quantity < 0 ||
    quantity > 99999999.99 ||
    !Number.isInteger(quantity * 100)
  ) {
    return NextResponse.json(
      { error: "Valid quantity is required" },
      { status: 400 }
    );
  }

  const itemLocation = location || "pantry";
  const validLocations = ["pantry", "fridge", "freezer", "other"];

  if (!validLocations.includes(itemLocation)) {
    return NextResponse.json(
      { error: "Invalid inventory location" },
      { status: 400 }
    );
  }

  const db = supabase as any;

  const { data: ingredient, error: ingredientError } = await db
    .from("Ingredient")
    .select("id")
    .eq("id", ingredient_id)
    .single();

  if (ingredientError || !ingredient) {
    return NextResponse.json(
      { error: "Ingredient not found" },
      { status: 404 }
    );
  }

  // This database function updates the aggregate inventory quantity
  // and creates the new lot in one transaction.
  const { data: inventoryId, error: addError } = await db.rpc(
    "add_inventory_with_lot",
    {
      p_ingredient_id: ingredient_id,
      p_quantity: quantity,
      p_unit: unit || null,
      p_location: itemLocation,
      p_expiration_date: expiration_date || null,
      p_min_quantity: min_quantity ?? null,
      p_notes: notes || null,
    }
  );

  if (addError) {
    console.error("Error adding inventory lot:", addError);

    if (addError.message?.includes("invalid_quantity")) {
      return NextResponse.json(
        { error: "Invalid quantity" },
        { status: 400 }
      );
    }

    if (addError.message?.includes("invalid_location")) {
      return NextResponse.json(
        { error: "Invalid inventory location" },
        { status: 400 }
      );
    }

    return NextResponse.json(
      { error: "Failed to add inventory item" },
      { status: 500 }
    );
  }

  // Return the updated aggregate item, including all of its lots.
  const { data: updatedItem, error: fetchError } = await db
    .from("user_inventory")
    .select(`
      *,
      ingredient:Ingredient (id, name),
      lots:inventory_lots (*)
    `)
    .eq("id", inventoryId)
    .eq("user_id", user.id)
    .single();

  if (fetchError || !updatedItem) {
    console.error("Error fetching updated inventory item:", fetchError);
    return NextResponse.json(
      { error: "Inventory was added, but could not be retrieved" },
      { status: 500 }
    );
  }

    updatedItem.lots = [...(updatedItem.lots || [])].sort(
    (a: any, b: any) => {
      if (!a.expiration_date && !b.expiration_date) {
        return a.created_at.localeCompare(b.created_at) ||
          a.id.localeCompare(b.id);
      }
      if (!a.expiration_date) return 1;
      if (!b.expiration_date) return -1;

      return (
        a.expiration_date.localeCompare(b.expiration_date) ||
        a.created_at.localeCompare(b.created_at) ||
        a.id.localeCompare(b.id)
      );
    }
  );

  return NextResponse.json(updatedItem, { status: 200 });
}

