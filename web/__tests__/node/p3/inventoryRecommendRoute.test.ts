/**
 * @jest-environment node
 *
 * P3 (M1 + M3): POST /api/inventory/recommend — the server-side gateway to the
 * gated Gemini recommender. The Python service is replaced by a mocked fetch.
 */

import { POST as RECOMMEND } from "@/app/api/inventory/recommend/route";
import { asOfDate } from "@/lib/receipt-shopping/asOfDate";
import {
  callRecommender,
  isGatedResponse,
  recommenderConfig,
  RecommenderError,
  toRecommendationItems,
} from "@/lib/inventory-recommend/gateway";
import type { InventoryRecommendRequest, InventoryRecommendResponse } from "@/types/data";
import { createClient } from "@/utils/supabase/server";

import { makeFakeSupabase, type FakeOptions } from "../../p2-support/fakeSupabase";

jest.mock("@/utils/supabase/server", () => ({ createClient: jest.fn() }));
jest.mock("@/lib/receipt-shopping/asOfDate", () => ({ asOfDate: jest.fn(() => "2026-11-10") }));

const USER = { id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa" };
const OTHER = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";

function gated(asOf = "2026-11-10", overrides: Partial<InventoryRecommendResponse> = {}) {
  const body: InventoryRecommendResponse = {
    recommendations: [
      {
        recipe_id: 52764,
        recipe_name: "Garides Saganaki",
        match_score: 25,
        ingredients_available: ["Olive Oil"],
        ingredients_missing: [],
        expiring_ingredients_used: [],
        reason: "Uses 1 of 8 ingredients you have.",
        evidence: [
          {
            ingredient_id: 2,
            ingredient_name: "Olive Oil",
            availability: "available",
            usable_quantity: 1,
            unit: "L",
            expiry_evidence: [],
            expiring_soon: false,
            excluded_quantity: 0,
            lots: [],
            verification_status: "verified",
          },
        ],
        verification: { status: "verified", reason_source: "canonical", issues: [] },
      },
    ],
    shopping_suggestions: [],
    overall_reasoning: "ok",
    safety: {
      rule_version: "expiry-evidence-v1",
      as_of_date: asOf,
      catalogue_version: "dataset-sha256:test",
      requested: 5,
      returned: 1,
      eligible_candidates: 49,
      ineligible_candidates: 1,
      excluded_lots: [],
      rejected: [],
      dropped_shopping_suggestions: [],
      notice: "Only 1 of 5 requested recipes passed the food-safety and evidence checks.",
    },
  };
  return { ...body, ...overrides };
}

// ---------------------------------------------------------------------------
describe("toRecommendationItems", () => {
  const names = new Map([[2, "Olive Oil"]]);

  it("maps rows to request items with the row id as lot id", () => {
    expect(
      toRecommendationItems(
        [{ id: "r1", ingredient_id: 2, quantity: "1.5", unit: "L", expiration_date: null }],
        names
      )
    ).toEqual([
      {
        ingredient_id: 2,
        name: "Olive Oil",
        quantity: 1.5,
        unit: "L",
        expiration_date: null,
        lot_id: "r1",
      },
    ]);
  });

  it("keeps expired rows so the backend can refuse recipes that need them", () => {
    const items = toRecommendationItems(
      [{ id: "r1", ingredient_id: 2, quantity: 1, unit: null, expiration_date: "2020-01-01" }],
      names
    );
    expect(items).toHaveLength(1);
    expect(items[0].expiration_date).toBe("2020-01-01");
  });

  it.each([0, -1, "abc", null, "NaN"])("drops a row whose quantity is %p", (quantity) => {
    expect(
      toRecommendationItems(
        [
          {
            id: "r1",
            ingredient_id: 2,
            quantity: quantity as number,
            unit: null,
            expiration_date: null,
          },
        ],
        names
      )
    ).toEqual([]);
  });

  it("names an ingredient missing from the lookup by id rather than dropping it", () => {
    const [item] = toRecommendationItems(
      [{ id: "r1", ingredient_id: 9, quantity: 1, unit: null, expiration_date: null }],
      names
    );
    expect(item.name).toBe("Ingredient #9");
  });
});

describe("isGatedResponse", () => {
  it("accepts a gated response for the same date", () => {
    expect(isGatedResponse(gated(), "2026-11-10")).toBe(true);
  });

  it.each([
    ["no safety report (pre-P3 backend)", { ...gated(), safety: undefined }],
    ["a safety report for another date", gated("2026-11-09")],
    [
      "a recommendation without evidence",
      gated("2026-11-10", {
        recommendations: [{ ...gated().recommendations[0], evidence: undefined }],
      }),
    ],
    ["no recommendations array", { ...gated(), recommendations: "x" }],
    ["null", null],
  ])("rejects %s", (_label, body) => {
    expect(isGatedResponse(body, "2026-11-10")).toBe(false);
  });
});

describe("callRecommender", () => {
  const request: InventoryRecommendRequest & { as_of_date: string } = {
    inventory: [],
    num_recipes: 5,
    as_of_date: "2026-11-10",
  };
  const config = { baseUrl: "http://py", timeoutMs: 1000 };

  it("posts to /inventory-recommend and returns a gated answer", async () => {
    const f = jest.fn(async () => ({ ok: true, status: 200, json: async () => gated() }));
    await expect(callRecommender(request, config, f as unknown as typeof fetch)).resolves.toEqual(
      gated()
    );
    expect(f).toHaveBeenCalledWith("http://py/inventory-recommend", expect.anything());
  });

  it("raises RecommenderError when the service is unreachable", async () => {
    const f = jest.fn(async () => {
      throw new Error("ECONNREFUSED");
    });
    await expect(
      callRecommender(request, config, f as unknown as typeof fetch)
    ).rejects.toBeInstanceOf(RecommenderError);
  });

  it("raises RecommenderError on a non-2xx answer", async () => {
    const f = jest.fn(async () => ({ ok: false, status: 500, json: async () => ({}) }));
    await expect(callRecommender(request, config, f as unknown as typeof fetch)).rejects.toThrow(
      /500/
    );
  });

  it("uses BACKEND_URL without a trailing slash", () => {
    expect(
      recommenderConfig({ BACKEND_URL: "http://x:8000/" } as unknown as NodeJS.ProcessEnv).baseUrl
    ).toBe("http://x:8000");
  });
});

// ---------------------------------------------------------------------------
describe("POST /api/inventory/recommend", () => {
  const mockFetch = jest.fn();
  const realFetch = global.fetch;

  function tables() {
    return {
      user_inventory: [
        {
          id: "i1",
          user_id: USER.id,
          ingredient_id: 1,
          quantity: "500",
          unit: "g",
          expiration_date: "2026-11-01",
        },
        {
          id: "i2",
          user_id: USER.id,
          ingredient_id: 2,
          quantity: "1",
          unit: "L",
          expiration_date: null,
        },
        {
          id: "i3",
          user_id: USER.id,
          ingredient_id: 3,
          quantity: "0",
          unit: "pcs",
          expiration_date: null,
        },
        {
          id: "i4",
          user_id: OTHER,
          ingredient_id: 4,
          quantity: "9",
          unit: "g",
          expiration_date: null,
        },
      ],
      Ingredient: [
        { id: 1, name: "Raw King Prawns" },
        { id: 2, name: "Olive Oil" },
        { id: 3, name: "Chopped Onion" },
        { id: 4, name: "Secret" },
      ],
    };
  }

  function withFake(options: FakeOptions = {}) {
    const fake = makeFakeSupabase({ user: USER, tables: tables(), ...options });
    (createClient as jest.Mock).mockResolvedValue(fake);
    return fake;
  }

  function backendReplies(body: unknown = gated(), status = 200) {
    mockFetch.mockImplementation(async () => ({
      ok: status < 300,
      status,
      json: async () => body,
    }));
  }

  const sent = () =>
    JSON.parse(String(mockFetch.mock.calls[0][1].body)) as InventoryRecommendRequest;

  const call = (body?: unknown) =>
    RECOMMEND(
      new Request("http://localhost/api/inventory/recommend", {
        method: "POST",
        body:
          body === undefined ? undefined : typeof body === "string" ? body : JSON.stringify(body),
      })
    );

  beforeAll(() => {
    global.fetch = mockFetch as unknown as typeof fetch;
  });
  afterAll(() => {
    global.fetch = realFetch;
  });
  beforeEach(() => {
    jest.clearAllMocks();
    (asOfDate as jest.Mock).mockReturnValue("2026-11-10");
    jest.spyOn(console, "error").mockImplementation(() => {});
    backendReplies();
  });
  afterEach(() => {
    (console.error as jest.Mock).mockRestore();
  });

  it("returns 401 without a session and never calls the backend", async () => {
    withFake({ user: null });
    expect((await call()).status).toBe(401);
    expect(mockFetch).not.toHaveBeenCalled();
  });

  it.each([
    ["not JSON", "{oops"],
    ["a client-supplied inventory", { inventory: [] }],
    ["a client-supplied date", { as_of_date: "2020-01-01" }],
    ["too many recipes", { num_recipes: 11 }],
    ["oversized preferences", { preferences: "A".repeat(4097) }],
  ])("returns 400 for %s", async (_label, body) => {
    withFake();
    expect((await call(body)).status).toBe(400);
    expect(mockFetch).not.toHaveBeenCalled();
  });

  it("sends the caller's whole inventory, expired rows included, with the server's date", async () => {
    withFake();
    const res = await call();
    expect(res.status).toBe(200);
    const req = sent();
    expect(req.as_of_date).toBe("2026-11-10");
    expect(req.num_recipes).toBe(5);
    expect(req.inventory).toEqual([
      {
        ingredient_id: 1,
        name: "Raw King Prawns",
        quantity: 500,
        unit: "g",
        expiration_date: "2026-11-01",
        lot_id: "i1",
      },
      {
        ingredient_id: 2,
        name: "Olive Oil",
        quantity: 1,
        unit: "L",
        expiration_date: null,
        lot_id: "i2",
      },
    ]);
  });

  it("never sends another user's rows", async () => {
    withFake();
    await call();
    expect(sent().inventory.map((i) => i.ingredient_id)).not.toContain(4);
  });

  it("passes preferences and a requested count through", async () => {
    withFake();
    await call({ preferences: "vegetarian", num_recipes: 2 });
    expect(sent()).toMatchObject({ preferences: "vegetarian", num_recipes: 2 });
  });

  it("returns the gated answer unchanged", async () => {
    withFake();
    const res = await call();
    expect(await res.json()).toEqual(gated());
  });

  it("returns 400 when nothing in the pantry has a usable quantity", async () => {
    withFake({ tables: { ...tables(), user_inventory: [] } });
    expect((await call()).status).toBe(400);
    expect(mockFetch).not.toHaveBeenCalled();
  });

  it("returns 502 when the backend answers without the P3 safety report", async () => {
    withFake();
    backendReplies({ ...gated(), safety: undefined });
    expect((await call()).status).toBe(502);
  });

  it("returns 502 when the safety report is for a different date", async () => {
    withFake();
    backendReplies(gated("2026-11-09"));
    expect((await call()).status).toBe(502);
  });

  it("returns 502 when the backend fails", async () => {
    withFake();
    backendReplies({ detail: "boom" }, 500);
    expect((await call()).status).toBe(502);
  });

  it("returns 500 when the inventory cannot be read", async () => {
    withFake({ failTables: { user_inventory: "db down" } });
    expect((await call()).status).toBe(500);
    expect(mockFetch).not.toHaveBeenCalled();
  });
});
