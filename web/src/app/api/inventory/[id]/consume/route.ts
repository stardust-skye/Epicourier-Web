
import { NextRequest, NextResponse } from "next/server";
import { createClient } from "@/utils/supabase/server";

export async function POST(
  request: NextRequest,
  { params }: { params: Promise<{ id: string }> }
) {
  const supabase = await createClient();
  const { id } = await params;

  const {
    data: { user },
    error: authError,
  } = await supabase.auth.getUser();

  if (authError || !user) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }

  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ error: "Invalid request body" }, { status: 400 });
  }

  if (!body || typeof body !== "object" || !("quantity" in body)) {
    return NextResponse.json({ error: "Quantity is required" }, { status: 400 });
  }

  const quantity = body.quantity;
  if (
    typeof quantity !== "number" ||
    !Number.isFinite(quantity) ||
    quantity <= 0 ||
    quantity > 99999999.99 ||
    Number(quantity.toFixed(2)) !== quantity
  ) {
    return NextResponse.json(
      { error: "Quantity must be a positive number with at most two decimal places" },
      { status: 400 }
    );
  }

  const { data: inventoryItem, error: inventoryError } = await supabase
    .from("user_inventory")
    .select("id")
    .eq("id", id)
    .eq("user_id", user.id)
    .single();

  if (inventoryError || !inventoryItem) {
    return NextResponse.json({ error: "Inventory item not found" }, { status: 404 });
  }

  const { data, error } = await supabase.rpc("consume_inventory_fefo", {
    p_inventory_id: id,
    p_quantity: quantity,
  });

  if (error) {
    const message = error.message ?? "";

    if (message.includes("insufficient_inventory")) {
      return NextResponse.json(
        { error: "Not enough inventory to use that amount" },
        { status: 409 }
      );
    }

    if (message.includes("inventory_lot_total_mismatch")) {
      return NextResponse.json(
        { error: "Inventory lots do not match the current inventory quantity" },
        { status: 409 }
      );
    }

    if (message.includes("inventory_not_found")) {
      return NextResponse.json({ error: "Inventory item not found" }, { status: 404 });
    }

    if (message.includes("invalid_quantity")) {
      return NextResponse.json({ error: "Invalid quantity" }, { status: 400 });
    }

    console.error("FEFO consumption error:", error);

    return NextResponse.json(
      { error: "Failed to consume inventory" },
      { status: 500 }
    );
  }

  return NextResponse.json({ result: data }, { status: 200 });
}
