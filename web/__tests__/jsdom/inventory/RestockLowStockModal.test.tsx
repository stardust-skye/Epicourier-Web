import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import RestockLowStockModal from "@/components/inventory/RestockLowStockModal";
import type { InventoryItemWithDetails } from "@/types/data";

const mockToast = jest.fn();
jest.mock("@/hooks/use-toast", () => ({
  useToast: () => ({ toast: mockToast }),
}));

const mockFetch = jest.fn();
global.fetch = mockFetch;

const makeItem = (
  id: string,
  name: string,
  quantity: number,
  minQuantity: number
): InventoryItemWithDetails => ({
  id,
  user_id: "user-1",
  ingredient_id: Number(id),
  quantity,
  unit: "kg",
  location: "pantry",
  expiration_date: null,
  min_quantity: minQuantity,
  notes: null,
  created_at: "2025-01-01",
  updated_at: "2025-01-01",
  ingredient: { id: Number(id), name } as InventoryItemWithDetails["ingredient"],
  lots: [],
  expiration_status: "good",
  days_until_expiration: null,
  is_low_stock: quantity <= minQuantity,
});

describe("RestockLowStockModal", () => {
  beforeEach(() => {
    jest.clearAllMocks();
    mockFetch.mockImplementation((url: string) => {
      if (url === "/api/shopping-lists") {
        return Promise.resolve({
          ok: true,
          json: async () => [{ id: "list-1", name: "Weekly groceries" }],
        });
      }
      return Promise.resolve({ ok: true, json: async () => ({ id: "new-item" }) });
    });
  });

  it("adds only positive shortfalls with the matching unit to the selected list", async () => {
    const onSuccess = jest.fn();
    render(
      <RestockLowStockModal
        isOpen
        onClose={jest.fn()}
        onSuccess={onSuccess}
        items={[
          makeItem("1", "Rice", 1.25, 4),
          makeItem("2", "Beans", 2, 2),
        ]}
      />
    );

    await screen.findByRole("option", { name: "Weekly groceries" });
    fireEvent.click(screen.getByRole("button", { name: /add to shopping list/i }));

    await waitFor(() => expect(onSuccess).toHaveBeenCalledWith("list-1"));
    expect(mockFetch).toHaveBeenCalledTimes(2);
    expect(mockFetch).toHaveBeenCalledWith(
      "/api/shopping-lists/list-1/items",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({
          item_name: "Rice",
          ingredient_id: 1,
          quantity: 2.75,
          unit: "kg",
          category: "Pantry",
        }),
      })
    );
  });

  it("reports failed item writes without claiming full success", async () => {
    mockFetch.mockImplementation((url: string) => {
      if (url === "/api/shopping-lists") {
        return Promise.resolve({
          ok: true,
          json: async () => [{ id: "list-1", name: "Weekly groceries" }],
        });
      }
      return Promise.resolve({ ok: false, json: async () => ({ error: "Write failed" }) });
    });

    render(
      <RestockLowStockModal
        isOpen
        onClose={jest.fn()}
        onSuccess={jest.fn()}
        items={[makeItem("1", "Rice", 1, 4)]}
      />
    );

    await screen.findByRole("option", { name: "Weekly groceries" });
    fireEvent.click(screen.getByRole("button", { name: /add to shopping list/i }));

    await waitFor(() =>
      expect(mockToast).toHaveBeenCalledWith(
        expect.objectContaining({
          title: "Restock failed",
          description: expect.stringContaining("Rice"),
          variant: "destructive",
        })
      )
    );
  });

  it("reports partial success and opens the destination list", async () => {
    mockFetch.mockImplementation((url: string, options?: RequestInit) => {
      if (url === "/api/shopping-lists") {
        return Promise.resolve({
          ok: true,
          json: async () => [{ id: "list-1", name: "Weekly groceries" }],
        });
      }
      const body = JSON.parse(String(options?.body)) as { item_name: string };
      return Promise.resolve({
        ok: body.item_name === "Rice",
        json: async () =>
          body.item_name === "Rice" ? { id: "new-item" } : { error: "Write failed" },
      });
    });

    const onSuccess = jest.fn();
    render(
      <RestockLowStockModal
        isOpen
        onClose={jest.fn()}
        onSuccess={onSuccess}
        items={[makeItem("1", "Rice", 1, 4), makeItem("2", "Beans", 1, 2)]}
      />
    );

    await screen.findByRole("option", { name: "Weekly groceries" });
    fireEvent.click(screen.getByRole("button", { name: /add to shopping list/i }));

    await waitFor(() => {
      expect(mockToast).toHaveBeenCalledWith(
        expect.objectContaining({
          title: "Restock partially completed",
          description: expect.stringContaining("Beans"),
          variant: "destructive",
        })
      );
      expect(onSuccess).toHaveBeenCalledWith("list-1");
    });
  });
});
