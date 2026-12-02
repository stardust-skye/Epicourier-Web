
import { NextRequest, NextResponse } from "next/server";
import { createClient } from "@/utils/supabase/server";
import {
  hasLocalDemoSession,
  isLocalDemoMode,
  LOCAL_DEMO_COOKIE,
} from "@/lib/local-demo-auth";
import { updateLocalDemoData } from "@/lib/local-demo-data";

export async function POST(
  request: NextRequest,
  { params }: { params: Promise<{ id: string }> }
) {
  const { id } = await params;

  if (isLocalDemoMode()) {
    if (!hasLocalDemoSession(request.cookies.get(LOCAL_DEMO_COOKIE)?.value)) {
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

    let status = 200;
    let result: { inventory_id: string; quantity_used: number; quantity_remaining: number } | null =
      null;
    updateLocalDemoData((data) => {
      const item = data.inventory.find((inventoryItem) => inventoryItem.id === id);
      if (!item) {
        status = 404;
        return;
      }
      if (quantity > item.quantity) {
        status = 409;
        return;
      }

      let remainingToUse = quantity;
      for (const lot of item.lots) {
        const usedFromLot = Math.min(lot.quantity, remainingToUse);
        lot.quantity = Number((lot.quantity - usedFromLot).toFixed(2));
        lot.updated_at = new Date().toISOString();
        remainingToUse = Number((remainingToUse - usedFromLot).toFixed(2));
        if (remainingToUse === 0) break;
      }

      item.quantity = Number((item.quantity - quantity).toFixed(2));
      item.updated_at = new Date().toISOString();
      result = {
        inventory_id: item.id,
        quantity_used: quantity,
        quantity_remaining: item.quantity,
      };
    });

    if (status === 404) {
      return NextResponse.json({ error: "Inventory item not found" }, { status });
    }
    if (status === 409) {
      return NextResponse.json(
        { error: "Not enough inventory to use that amount" },
        { status }
      );
    }

    return NextResponse.json({ result }, { status });
  }

  const supabase = await createClient();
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
