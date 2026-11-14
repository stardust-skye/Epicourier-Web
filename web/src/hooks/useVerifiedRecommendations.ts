"use client";

/**
 * P3 (M1 + M3): state for the "AI suggestions (verified)" flow on the inventory
 * page. The browser sends nothing about the pantry — POST /api/inventory/recommend
 * reads the full inventory server-side — and receives recommendations that have
 * passed the backend's expiry gate and catalogue verification.
 */

import { useCallback, useState } from "react";

import type { InventoryRecommendResponse } from "@/types/data";

export interface VerifiedRecommendationsOptions {
  onError?: (message: string) => void;
  fetchImpl?: typeof fetch;
}

export interface VerifiedRecommendationsRequest {
  preferences?: string;
  num_recipes?: number;
}

export function useVerifiedRecommendations(options: VerifiedRecommendationsOptions = {}) {
  const { onError, fetchImpl } = options;
  const [isOpen, setIsOpen] = useState(false);
  const [isLoading, setIsLoading] = useState(false);
  const [data, setData] = useState<InventoryRecommendResponse | null>(null);

  const close = useCallback(() => {
    setIsOpen(false);
    setData(null);
  }, []);

  const request = useCallback(
    async (body: VerifiedRecommendationsRequest = {}) => {
      setIsOpen(true);
      setIsLoading(true);
      setData(null);
      try {
        const res = await (fetchImpl ?? fetch)("/api/inventory/recommend", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        });
        const json = (await res.json().catch(() => null)) as
          | InventoryRecommendResponse
          | { error?: string }
          | null;
        if (!res.ok || !json || !("recommendations" in json)) {
          const message =
            (json && "error" in json && json.error) || `Request failed (${res.status})`;
          setIsOpen(false);
          onError?.(message);
          return;
        }
        setData(json);
      } catch {
        setIsOpen(false);
        onError?.("Could not reach the recommendation service");
      } finally {
        setIsLoading(false);
      }
    },
    [fetchImpl, onError]
  );

  return { isOpen, isLoading, data, request, close };
}
