"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { Loader2 } from "lucide-react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { useToast } from "@/hooks/use-toast";
import type { InventoryItemWithDetails } from "@/types/data";

interface RestockLowStockModalProps {
  items: InventoryItemWithDetails[];
  isOpen: boolean;
  onClose: () => void;
  onSuccess: (listId: string) => void;
}

interface ShoppingListOption {
  id: string;
  name: string;
}

export default function RestockLowStockModal({
  items,
  isOpen,
  onClose,
  onSuccess,
}: RestockLowStockModalProps) {
  const [lists, setLists] = useState<ShoppingListOption[]>([]);
  const [selectedListId, setSelectedListId] = useState("");
  const [loadingLists, setLoadingLists] = useState(false);
  const [saving, setSaving] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const { toast } = useToast();

  const restockItems = useMemo(
    () =>
      items.filter(
        (item) =>
          item.min_quantity !== null &&
          item.min_quantity > item.quantity &&
          item.ingredient?.name
      ),
    [items]
  );

  useEffect(() => {
    if (!isOpen) return;

    let active = true;
    setLoadingLists(true);
    setLoadError(null);
    fetch("/api/shopping-lists")
      .then(async (response) => {
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || "Failed to load shopping lists");
        if (!Array.isArray(data)) throw new Error("Shopping list response was invalid");
        if (active) {
          setLists(data.map(({ id, name }) => ({ id, name })));
          setSelectedListId(data[0]?.id ?? "");
        }
      })
      .catch((error: unknown) => {
        if (active) {
          setLoadError(error instanceof Error ? error.message : "Failed to load shopping lists");
        }
      })
      .finally(() => {
        if (active) setLoadingLists(false);
      });

    return () => {
      active = false;
    };
  }, [isOpen]);

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (saving || !selectedListId || restockItems.length === 0) return;

    setSaving(true);
    const results = await Promise.allSettled(
      restockItems.map(async (item) => {
        const quantity = Number((item.min_quantity! - item.quantity).toFixed(2));
        const response = await fetch(`/api/shopping-lists/${selectedListId}/items`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            item_name: item.ingredient.name,
            ingredient_id: item.ingredient_id,
            quantity,
            unit: item.unit,
            category: "Pantry",
          }),
        });
        const result = await response.json();
        if (!response.ok) {
          throw new Error(result.error || `Failed to add ${item.ingredient.name}`);
        }
        return item.ingredient.name;
      })
    );
    setSaving(false);

    const added = results.filter((result) => result.status === "fulfilled").length;
    const failedNames = results.flatMap((result, index) =>
      result.status === "rejected" ? [restockItems[index].ingredient.name] : []
    );

    if (added === 0) {
      toast({
        title: "Restock failed",
        description: `Could not add ${failedNames.join(", ")}. Please try again.`,
        variant: "destructive",
      });
      return;
    }

    toast({
      title: failedNames.length > 0 ? "Restock partially completed" : "Restock list updated",
      description:
        failedNames.length > 0
          ? `${added} item${added === 1 ? "" : "s"} added. Could not add: ${failedNames.join(", ")}.`
          : `${added} low-stock item${added === 1 ? "" : "s"} added to the selected list.`,
      variant: failedNames.length > 0 ? "destructive" : undefined,
    });
    onSuccess(selectedListId);
  };

  const handleClose = () => {
    if (!saving) onClose();
  };

  return (
    <Dialog open={isOpen} onOpenChange={handleClose}>
      <DialogContent className="max-h-[90vh] overflow-y-auto border-4 border-black bg-amber-50 p-0 shadow-[8px_8px_0px_0px_rgba(0,0,0,1)] sm:max-w-lg">
        <form onSubmit={handleSubmit}>
          <DialogHeader className="border-b-4 border-black bg-yellow-300 p-6">
            <DialogTitle className="text-xl font-black uppercase">Restock low-stock items</DialogTitle>
            <DialogDescription className="font-bold text-gray-800">
              Add the amount needed to reach each item&apos;s minimum quantity.
            </DialogDescription>
          </DialogHeader>

          <div className="space-y-4 p-6">
            <div className="max-h-48 space-y-2 overflow-y-auto">
              {restockItems.map((item) => (
                <div
                  key={item.id}
                  className="flex items-center justify-between border-2 border-black bg-white px-3 py-2 text-sm"
                >
                  <span className="font-bold">{item.ingredient.name}</span>
                  <span>
                    Need {(item.min_quantity! - item.quantity).toFixed(2).replace(/\.?0+$/, "")}
                    {item.unit ? ` ${item.unit}` : ""}
                  </span>
                </div>
              ))}
            </div>

            {loadingLists ? (
              <p className="flex items-center gap-2 text-sm font-semibold">
                <Loader2 className="size-4 animate-spin" /> Loading shopping lists...
              </p>
            ) : loadError ? (
              <p role="alert" className="text-sm font-bold text-red-700">{loadError}</p>
            ) : lists.length === 0 ? (
              <p className="text-sm font-semibold">
                Create a shopping list before restocking.{" "}
                <Link href="/dashboard/shopping" className="underline">
                  Go to Shopping Lists
                </Link>
              </p>
            ) : (
              <div>
                <label htmlFor="restock-list" className="mb-2 block text-sm font-bold">
                  Add items to
                </label>
                <select
                  id="restock-list"
                  value={selectedListId}
                  onChange={(event) => setSelectedListId(event.target.value)}
                  className="brutalism-input w-full px-3 py-2"
                  disabled={saving}
                >
                  {lists.map((list) => (
                    <option key={list.id} value={list.id}>{list.name}</option>
                  ))}
                </select>
              </div>
            )}
          </div>

          <DialogFooter className="border-t-4 border-black bg-gray-100 p-4">
            <button
              type="button"
              onClick={handleClose}
              disabled={saving}
              className="brutalism-button-neutral px-4 py-2"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={
                saving ||
                loadingLists ||
                !!loadError ||
                lists.length === 0 ||
                restockItems.length === 0
              }
              className="brutalism-button-primary flex items-center gap-2 px-4 py-2 disabled:opacity-50"
            >
              {saving ? <Loader2 className="size-4 animate-spin" /> : null}
              {saving ? "Adding..." : "Add to shopping list"}
            </button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
