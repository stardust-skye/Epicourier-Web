import { existsSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { randomUUID } from "node:crypto";
import { LOCAL_DEMO_USER_ID } from "@/lib/local-demo-auth";

export interface LocalDemoInventoryItem {
  id: string;
  user_id: string;
  ingredient_id: number;
  quantity: number;
  unit: string | null;
  location: "pantry" | "fridge" | "freezer" | "other";
  expiration_date: string | null;
  min_quantity: number | null;
  notes: string | null;
  created_at: string;
  updated_at: string;
  ingredient: { id: number; name: string };
  lots: {
    id: string;
    inventory_id: string;
    quantity: number;
    expiration_date: string | null;
    source: "manual";
    created_at: string;
    updated_at: string;
  }[];
}

export interface LocalDemoShoppingList {
  id: string;
  user_id: string;
  name: string;
  description: string | null;
  is_archived: boolean;
  created_at: string;
  updated_at: string;
}

export interface LocalDemoShoppingListItem {
  id: string;
  shopping_list_id: string;
  ingredient_id: number | null;
  item_name: string;
  quantity: number;
  unit: string | null;
  category: string;
  is_checked: boolean;
  position: number;
  notes: string | null;
  created_at: string;
}

export interface LocalDemoData {
  inventory: LocalDemoInventoryItem[];
  shoppingLists: LocalDemoShoppingList[];
  shoppingListItems: LocalDemoShoppingListItem[];
}

const dataPath = join(process.cwd(), ".local-demo-data.json");

function createSeedData(): LocalDemoData {
  const now = new Date().toISOString();
  const inventoryId = "demo-rice";
  const listId = "demo-shopping-list";

  return {
    inventory: [
      {
        id: inventoryId,
        user_id: LOCAL_DEMO_USER_ID,
        ingredient_id: 1,
        quantity: 3,
        unit: "kg",
        location: "pantry",
        expiration_date: null,
        min_quantity: 2,
        notes: null,
        created_at: now,
        updated_at: now,
        ingredient: { id: 1, name: "Rice" },
        lots: [
          {
            id: "demo-rice-lot",
            inventory_id: inventoryId,
            quantity: 3,
            expiration_date: null,
            source: "manual",
            created_at: now,
            updated_at: now,
          },
        ],
      },
    ],
    shoppingLists: [
      {
        id: listId,
        user_id: LOCAL_DEMO_USER_ID,
        name: "Demo Shopping List",
        description: "Local-only list for the inventory demo",
        is_archived: false,
        created_at: now,
        updated_at: now,
      },
    ],
    shoppingListItems: [],
  };
}

function saveLocalDemoData(data: LocalDemoData): void {
  const temporaryPath = `${dataPath}.${process.pid}.tmp`;
  writeFileSync(temporaryPath, JSON.stringify(data, null, 2), "utf8");
  renameSync(temporaryPath, dataPath);
}

export function readLocalDemoData(): LocalDemoData {
  if (!existsSync(dataPath)) {
    const seed = createSeedData();
    saveLocalDemoData(seed);
    return seed;
  }

  return JSON.parse(readFileSync(dataPath, "utf8")) as LocalDemoData;
}

export function updateLocalDemoData(
  update: (data: LocalDemoData) => void
): LocalDemoData {
  const data = readLocalDemoData();
  update(data);
  saveLocalDemoData(data);
  return data;
}

export function createLocalDemoId(): string {
  return randomUUID();
}
