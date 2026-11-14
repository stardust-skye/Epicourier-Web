/**
 * @jest-environment jsdom
 *
 * P3 (M1 + M3): the inventory page's "AI Suggestions (verified)" button goes
 * through the server gateway with no pantry data in the body, and renders the
 * gated answer in the recommendation modal. The P2 "Suggest Recipes" flow is
 * untouched (covered by __tests__/jsdom/p2/receipt/InventoryPageRanking.test.tsx).
 */

import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import "@testing-library/jest-dom";

import InventoryPage from "@/app/dashboard/inventory/page";
import type { InventoryRecommendResponse } from "@/types/data";

const mockToast = jest.fn();
jest.mock("@/hooks/use-toast", () => ({
  useToast: () => ({ toast: mockToast }),
}));

const mockFetch = jest.fn();
global.fetch = mockFetch as unknown as typeof fetch;

class ResizeObserverStub {
  observe() {}
  unobserve() {}
  disconnect() {}
}
global.ResizeObserver = ResizeObserverStub as unknown as typeof ResizeObserver;

const ITEM = {
  id: "inv-1",
  user_id: "u",
  ingredient_id: 1,
  quantity: 500,
  unit: "g",
  location: "fridge",
  expiration_date: "2026-11-01",
  min_quantity: null,
  notes: null,
  created_at: "",
  updated_at: "",
  ingredient: { id: 1, name: "Raw King Prawns" },
  expiration_status: "expired",
  days_until_expiration: -9,
  is_low_stock: false,
};

const SUMMARY = {
  total_items: 1,
  expiring_soon: 0,
  expired: 1,
  low_stock: 0,
  by_location: { pantry: 0, fridge: 1, freezer: 0, other: 0 },
};

const GATED: InventoryRecommendResponse = {
  recommendations: [],
  shopping_suggestions: [],
  overall_reasoning: "No recipe passed the food-safety and evidence checks for this pantry.",
  safety: {
    rule_version: "expiry-evidence-v1",
    as_of_date: "2026-11-10",
    catalogue_version: "dataset-sha256:test",
    requested: 5,
    returned: 0,
    eligible_candidates: 49,
    ineligible_candidates: 1,
    excluded_lots: [
      {
        lot_id: "inv-1",
        ingredient_id: 1,
        name: "Raw King Prawns",
        expiration_date: "2026-11-01",
        reason: "expired",
      },
    ],
    rejected: [
      { recipe_id: 52764, recipe_name: "Garides Saganaki", reasons: ["expired_only_requirement"] },
    ],
    dropped_shopping_suggestions: [],
    notice: "Only 0 of 5 requested recipes passed the food-safety and evidence checks.",
  },
};

function json(body: unknown, status = 200) {
  return Promise.resolve({ ok: status < 300, status, json: () => Promise.resolve(body) });
}

function routes(recommend: () => Promise<unknown>) {
  mockFetch.mockImplementation((url: string) => {
    const u = String(url);
    if (u === "/api/inventory/recommend") return recommend();
    if (u.startsWith("/api/inventory")) return json({ items: [ITEM], summary: SUMMARY });
    if (u === "/api/shopping-lists") return json([]);
    return json({});
  });
}

async function clickVerified() {
  render(<InventoryPage />);
  const button = await screen.findByRole("button", { name: /ai suggestions \(verified\)/i });
  await waitFor(() => expect(button).toBeEnabled());
  fireEvent.click(button);
}

beforeEach(() => {
  jest.clearAllMocks();
});

describe("InventoryPage → verified AI suggestions", () => {
  it("posts only a count to the server gateway, never pantry data or the Python URL", async () => {
    routes(() => json(GATED));
    await clickVerified();
    await waitFor(() =>
      expect(mockFetch.mock.calls.some(([u]) => u === "/api/inventory/recommend")).toBe(true)
    );
    const [, init] = mockFetch.mock.calls.find(([u]) => u === "/api/inventory/recommend")!;
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body)).toEqual({ num_recipes: 5 });
    expect(mockFetch.mock.calls.some(([u]) => String(u).startsWith("http"))).toBe(false);
  });

  it("shows the safety report: the expired prawns and the withheld recipe", async () => {
    routes(() => json(GATED));
    await clickVerified();
    expect(await screen.findByTestId("safety-panel")).toBeInTheDocument();
    expect(screen.getByTestId("excluded-lots")).toHaveTextContent("Raw King Prawns (expired");
    expect(screen.getByTestId("withheld-suggestions")).toHaveTextContent("Garides Saganaki");
  });

  it("reports an unavailable service with a toast", async () => {
    routes(() => json({ error: "Recommendation service unavailable" }, 502));
    await clickVerified();
    await waitFor(() =>
      expect(mockToast).toHaveBeenCalledWith(
        expect.objectContaining({
          title: "AI suggestions unavailable",
          description: "Recommendation service unavailable",
        })
      )
    );
    expect(screen.queryByTestId("safety-panel")).not.toBeInTheDocument();
  });
});
