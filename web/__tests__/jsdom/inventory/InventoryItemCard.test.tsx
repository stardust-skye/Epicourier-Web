import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import InventoryItemCard from "@/components/inventory/InventoryItemCard";
import type { InventoryItemWithDetails } from "@/types/data";

const item: InventoryItemWithDetails = {
  id: "inventory-1",
  user_id: "user-1",
  ingredient_id: 1,
  quantity: 5,
  unit: "kg",
  location: "pantry",
  expiration_date: null,
  min_quantity: 2,
  notes: null,
  created_at: "2025-01-01",
  updated_at: "2025-01-01",
  ingredient: { id: 1, name: "Rice" } as InventoryItemWithDetails["ingredient"],
  lots: [],
  expiration_status: "good",
  days_until_expiration: null,
  is_low_stock: false,
};

describe("InventoryItemCard consumption", () => {
  it("passes the entered amount to the inventory consumption handler", async () => {
    const onConsume = jest.fn().mockResolvedValue(undefined);
    render(
      <InventoryItemCard
        item={item}
        onEdit={jest.fn()}
        onDelete={jest.fn()}
        onConsume={onConsume}
      />
    );

    fireEvent.click(screen.getByRole("button", { name: /use inventory/i }));
    fireEvent.change(screen.getByRole("spinbutton", { name: /quantity to use/i }), {
      target: { value: "2.5" },
    });
    fireEvent.click(screen.getByRole("button", { name: /confirm/i }));

    await waitFor(() => expect(onConsume).toHaveBeenCalledWith(item, 2.5));
  });
});
