
import { createClient } from "@/utils/supabase/server";
import { NextRequest, NextResponse } from "next/server";
import type { UpdateInventoryItemRequest } from "@/types/data";
import { calculateExpirationStatus } from "@/utils/inventory/expiration";

interface RouteParams {
  params: Promise<{ id: string }>;
}

/**
 * Sort inventory lots using FEFO:
 * First Expiring, First Out.
 * Lots without expiration dates come last.
 */
function sortLots(lots: any[] = []) {
  return [...lots].sort((a, b) => {
    if (!a.expiration_date && !b.expiration_date) {
      return (
        a.created_at.localeCompare(b.created_at) ||
        a.id.localeCompare(b.id)
      );
    }

    if (!a.expiration_date) return 1;
    if (!b.expiration_date) return -1;

    return (
      a.expiration_date.localeCompare(b.expiration_date) ||
      a.created_at.localeCompare(b.created_at) ||
      a.id.localeCompare(b.id)
    );
  });
}

/**
 * GET /api/inventory/[id]
 * Get a single inventory item with its lots.
 */
export async function GET(request: NextRequest, { params }: RouteParams) {
  const supabase = await createClient();
  const { id } = await params;

  const {
    data: { user },
    error: authError,
  } = await supabase.auth.getUser();

  if (authError || !user) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  const db = supabase as any;

  const { data: item, error } = await db
    .from("user_inventory")
    .select(`
      *,
      ingredient:Ingredient (id, name),
      lots:inventory_lots (*)
    `)
    .eq("id", id)
    .eq("user_id", user.id)
    .single();

  if (error || !item) {
    return NextResponse.json(
      { error: "Inventory item not found" },
      { status: 404 }
    );
  }

  const { status, daysUntil } = calculateExpirationStatus(
    item.expiration_date
  );

  return NextResponse.json({
    ...item,
    lots: sortLots(item.lots || []),
    expiration_status: status,
    days_until_expiration: daysUntil,
    is_low_stock:
      item.min_quantity !== null &&
      item.quantity <= item.min_quantity,
  });
}

/**
 * PUT /api/inventory/[id]
 * Update an inventory item while keeping its lots synchronized.
 */
export async function PUT(request: NextRequest, { params }: RouteParams) {
  const supabase = await createClient();
  const { id } = await params;

  const {
    data: { user },
    error: authError,
  } = await supabase.auth.getUser();

  if (authError || !user) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  let body: UpdateInventoryItemRequest;

  try {
    body = await request.json();
  } catch {
    return NextResponse.json(
      { error: "Invalid request body" },
      { status: 400 }
    );
  }

  const {
    quantity,
    unit,
    location,
    expiration_date,
    min_quantity,
    notes,
  } = body;

  // Validate quantity against the database NUMERIC(10, 2) column.
  if (
    quantity !== undefined &&
    (typeof quantity !== "number" ||
      !Number.isFinite(quantity) ||
      quantity < 0 ||
      quantity > 99999999.99 ||
      !Number.isInteger(quantity * 100))
  ) {
    return NextResponse.json(
      { error: "Invalid quantity. Use a non-negative number with at most two decimal places." },
      { status: 400 }
    );
  }

  const validLocations = ["pantry", "fridge", "freezer", "other"];

  if (location !== undefined && !validLocations.includes(location)) {
    return NextResponse.json(
      { error: "Invalid location" },
      { status: 400 }
    );
  }

  const db = supabase as any;

  // Verify ownership and retrieve the current item.
  const { data: existing, error: existingError } = await db
    .from("user_inventory")
    .select("id, quantity, expiration_date")
    .eq("id", id)
    .eq("user_id", user.id)
    .single();

  if (existingError || !existing) {
    return NextResponse.json(
      { error: "Inventory item not found" },
      { status: 404 }
    );
  }

  // If expiration is explicitly changed, apply it to existing lots.
  if (expiration_date !== undefined) {
    const { error: lotUpdateError } = await db
      .from("inventory_lots")
      .update({
        expiration_date: expiration_date || null,
        updated_at: new Date().toISOString(),
      })
      .eq("inventory_id", id);

    if (lotUpdateError) {
      console.error("Error updating lot expiration dates:", lotUpdateError);
      return NextResponse.json(
        { error: "Failed to update lot expiration dates" },
        { status: 500 }
      );
    }
  }

  // Adjust lot quantities through the database function.
  if (quantity !== undefined) {
    const { error: quantityError } = await db.rpc(
      "set_inventory_quantity",
      {
        p_inventory_id: id,
        p_quantity: quantity,
        p_expiration_date:
          expiration_date !== undefined
            ? expiration_date || null
            : existing.expiration_date,
      }
    );

    if (quantityError) {
      console.error("Error synchronizing inventory lots:", quantityError);

      if (quantityError.message?.includes("inventory_lot_total_mismatch")) {
        return NextResponse.json(
          { error: "Inventory lots do not match the current inventory quantity" },
          { status: 409 }
        );
      }

      if (quantityError.message?.includes("invalid_quantity")) {
        return NextResponse.json(
          { error: "Invalid quantity" },
          { status: 400 }
        );
      }

      return NextResponse.json(
        { error: "Failed to update inventory quantity" },
        { status: 500 }
      );
    }
  }

  // Update the remaining aggregate fields.
  const updateData: Record<string, unknown> = {
    updated_at: new Date().toISOString(),
  };

  if (unit !== undefined) updateData.unit = unit || null;
  if (location !== undefined) updateData.location = location;
  if (min_quantity !== undefined) updateData.min_quantity = min_quantity;
  if (notes !== undefined) updateData.notes = notes || null;

  if (expiration_date !== undefined) {
    updateData.expiration_date = expiration_date || null;
  }

  const hasOtherUpdates =
    unit !== undefined ||
    location !== undefined ||
    min_quantity !== undefined ||
    notes !== undefined ||
    expiration_date !== undefined;

  if (hasOtherUpdates) {
    const { error: updateError } = await db
      .from("user_inventory")
      .update(updateData)
      .eq("id", id)
      .eq("user_id", user.id);

    if (updateError) {
      console.error("Error updating inventory item:", updateError);
      return NextResponse.json(
        { error: "Failed to update inventory item" },
        { status: 500 }
      );
    }
  }

  // Fetch the final updated item and its lots.
  const { data: updated, error: fetchError } = await db
    .from("user_inventory")
    .select(`
      *,
      ingredient:Ingredient (id, name),
      lots:inventory_lots (*)
    `)
    .eq("id", id)
    .eq("user_id", user.id)
    .single();

  if (fetchError || !updated) {
    console.error("Error fetching updated inventory item:", fetchError);
    return NextResponse.json(
      { error: "Failed to retrieve updated inventory item" },
      { status: 500 }
    );
  }

  const { status, daysUntil } = calculateExpirationStatus(
    updated.expiration_date
  );

  return NextResponse.json({
    ...updated,
    lots: sortLots(updated.lots || []),
    expiration_status: status,
    days_until_expiration: daysUntil,
    is_low_stock:
      updated.min_quantity !== null &&
      updated.quantity <= updated.min_quantity,
  });
}

/**
 * DELETE /api/inventory/[id]
 * Delete an inventory item. Its lots are removed through ON DELETE CASCADE.
 */
export async function DELETE(request: NextRequest, { params }: RouteParams) {
  const supabase = await createClient();
  const { id } = await params;

  const {
    data: { user },
    error: authError,
  } = await supabase.auth.getUser();

  if (authError || !user) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  const { error: deleteError } = await supabase
    .from("user_inventory")
    .delete()
    .eq("id", id)
    .eq("user_id", user.id);

  if (deleteError) {
    console.error("Error deleting inventory item:", deleteError);
    return NextResponse.json(
      { error: "Failed to delete inventory item" },
      { status: 500 }
    );
  }

  return NextResponse.json({ success: true }, { status: 200 });
}

