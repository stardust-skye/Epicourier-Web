
import { NextRequest, NextResponse } from "next/server";
import { createClient } from "@/utils/supabase/server";

export async function POST(
  request: NextRequest,
  { params }: { params: Promise<{ id: string }> }
) {
  try {
    const supabase = await createClient();
    const { id } = await params;

    const {
      data: { user },
      error: authError,
    } = await supabase.auth.getUser();

    if (authError || !user) {
      return NextResponse.json(
        { error: "Unauthorized" },
        { status: 401 }
      );
    }

    const body = await request.json();
    const quantity = Number(body.quantity);

    if (!Number.isFinite(quantity) || quantity <= 0) {
      return NextResponse.json(
        { error: "Quantity must be a positive number" },
        { status: 400 }
      );
    }

    // Verify that the inventory item belongs to the authenticated user
    const { data: inventoryItem, error: inventoryError } = await supabase
      .from("user_inventory")
      .select("id")
      .eq("id", id)
      .eq("user_id", user.id)
      .single();

    if (inventoryError || !inventoryItem) {
      return NextResponse.json(
        { error: "Inventory item not found" },
        { status: 404 }
      );
    }

    // Call the database function that consumes inventory using FEFO
    const { data, error } = await supabase.rpc(
      "consume_inventory_fefo" as never,
      {
        p_inventory_id: id,
        p_quantity: quantity,
      } as never
    );

    if (error) {
      const message = error.message ?? "";

      if (
        message.includes("insufficient_inventory") ||
        message.includes("inventory_lot_total_mismatch")
      ) {
        return NextResponse.json(
          { error: message },
          { status: 409 }
        );
      }

      if (message.includes("inventory_not_found")) {
        return NextResponse.json(
          { error: "Inventory item not found" },
          { status: 404 }
        );
      }

      if (message.includes("invalid_quantity")) {
        return NextResponse.json(
          { error: "Invalid quantity" },
          { status: 400 }
        );
      }

      console.error("FEFO consumption error:", error);

      return NextResponse.json(
        { error: "Failed to consume inventory" },
        { status: 500 }
      );
    }

    return NextResponse.json(
      { result: data },
      { status: 200 }
    );
  } catch (error) {
    console.error("Consume inventory API error:", error);

    return NextResponse.json(
      { error: "Internal server error" },
      { status: 500 }
    );
  }
}
