/**
 * Tests for POST /api/inventory/[id]/consume
 * @jest-environment node
 */

import { POST } from "@/app/api/inventory/[id]/consume/route";
import { createClient } from "@/utils/supabase/server";
import { NextRequest } from "next/server";

jest.mock("@/utils/supabase/server", () => ({
  createClient: jest.fn(),
}));

const makeRequest = (body: unknown) =>
  new NextRequest("http://localhost:3000/api/inventory/item-1/consume", {
    method: "POST",
    body: JSON.stringify(body),
    headers: { "Content-Type": "application/json" },
  });

const makeClient = (rpcResult: { data?: unknown; error?: { message: string } | null } = {}) => {
  const rpc = jest.fn().mockResolvedValue({
    data: rpcResult.data ?? { remaining_quantity: 3 },
    error: rpcResult.error ?? null,
  });
  const single = jest.fn().mockResolvedValue({ data: { id: "item-1" }, error: null });
  const eqUser = jest.fn().mockReturnValue({ single });
  const eqId = jest.fn().mockReturnValue({ eq: eqUser });
  const select = jest.fn().mockReturnValue({ eq: eqId });
  const from = jest.fn().mockReturnValue({ select });

  return {
    client: {
      auth: { getUser: jest.fn().mockResolvedValue({ data: { user: { id: "user-1" } }, error: null }) },
      from,
      rpc,
    },
    rpc,
  };
};

describe("POST /api/inventory/[id]/consume", () => {
  beforeEach(() => {
    jest.clearAllMocks();
  });

  it("uses the FEFO RPC for valid amounts", async () => {
    const { client, rpc } = makeClient();
    (createClient as jest.Mock).mockResolvedValue(client);

    const response = await POST(makeRequest({ quantity: 1.25 }), {
      params: Promise.resolve({ id: "item-1" }),
    });

    expect(response.status).toBe(200);
    expect(rpc).toHaveBeenCalledWith("consume_inventory_fefo", {
      p_inventory_id: "item-1",
      p_quantity: 1.25,
    });
  });

  it("rejects amounts that exceed the supported decimal precision", async () => {
    const { client, rpc } = makeClient();
    (createClient as jest.Mock).mockResolvedValue(client);

    const response = await POST(makeRequest({ quantity: 1.234 }), {
      params: Promise.resolve({ id: "item-1" }),
    });

    expect(response.status).toBe(400);
    expect(rpc).not.toHaveBeenCalled();
  });

  it("returns a conflict when inventory is insufficient", async () => {
    const { client } = makeClient({ error: { message: "insufficient_inventory" } });
    (createClient as jest.Mock).mockResolvedValue(client);

    const response = await POST(makeRequest({ quantity: 10 }), {
      params: Promise.resolve({ id: "item-1" }),
    });

    expect(response.status).toBe(409);
    await expect(response.json()).resolves.toEqual({
      error: "Not enough inventory to use that amount",
    });
  });
});
