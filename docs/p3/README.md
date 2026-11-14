# Project 3: M1 and M3, safer and verifiable pantry recommendations

This covers two of the four Project 3 milestones from the P3 plan:

- **M1: Enforced expiry safety.** The rule "never recommend recipes that rely only on expired food" is now enforced by application code. Before, it was only an instruction in the Gemini prompt.
- **M3: Catalogue-grounded verification.** Gemini's answer is treated as an untrusted proposal. Every recipe and ingredient it mentions is checked against the real recipe data. The ingredient facts shown to the user are built by the server, not copied from the model.

The full design (rule semantics, verification policy, evidence format, measured results) is in [safety-and-evidence.md](safety-and-evidence.md). This README is the summary.

---

## Before and after

| | Inherited (Project 2) | After M1 + M3 |
|---|---|---|
| Expiry rule | One line of prompt text (`NEVER recommend recipes that ONLY use EXPIRED items`). Nothing checked it. | A pure function decides which recipes are safe. It runs before Gemini is called and again on Gemini's answer. |
| Expired stock | Shown to Gemini with an ❌ marker. | Counts as zero usable quantity. A recipe that would need it is never returned. |
| Recipe IDs from Gemini | Returned as supplied. | Must be one of the recipes offered in this request, or the recommendation is rejected. |
| Ingredient lists ("you have", "missing", "expiring") | Model-written strings, shown as fact. | Rebuilt by the server from recipe data and the user's inventory. Model claims are checked and corrections are recorded. |
| Explanation text | Model prose, shown as is. | Kept only if all of the model's ingredient claims check out. Otherwise it's replaced with an explanation generated from the data. |
| Too few good recipes | The list could be filled with whatever the model returned. | Fewer results, plus a notice explaining why. |
| Web UI | The Gemini recommendation popup had been unmounted in P2. | Remounted behind a new **AI Suggestions (verified)** button, with Verified/Corrected badges and a safety panel. |
| Bad model output | Malformed recommendations crashed the request with a 500. | Bad items are dropped and the rest are still returned. Only unparseable JSON still raises an error, as before. |

---

## M1: Deterministic expiry gate

**Code:** [`backend/api/pantry_safety.py`](../../backend/api/pantry_safety.py). It has no I/O and no model, so it can be tested on its own.

**Rule `expiry-evidence-v1`.** The receipt-v1 scorer and the P3 M0 corpus use the same date boundary.

1. An inventory item is **usable** if it has no expiry date, or it expires on or after `as_of_date`. Expiring today counts as usable.
2. Expired items contribute **zero** usable quantity.
3. An item with an unreadable expiry date, or a quantity that isn't a positive number, also contributes zero. The gate fails safe.
4. Each ingredient a recipe needs gets one status: `available`, `insufficient`, `missing`, `expired_only` or `unverified_expiry`.
5. A recipe with any `expired_only` or `unverified_expiry` ingredient is **ineligible**.

**How it's wired in:**

- **Before the model call:** safe recipes are ranked (most expiring-soon ingredients first, then best coverage). Only those are shown to Gemini.
- **After the model call:** every proposal goes through the gate again.
- **No safe candidates:** Gemini isn't called at all.
- **The date:** the request has a new optional `as_of_date` field. The default is today in `America/New_York`, or `RECEIPT_TIME_ZONE` if set, which is the same rule P2 uses.

**Request validation:** quantities must be positive and finite. Names are limited to 512 characters and preferences to 4096. Preferences are wrapped in `<user_preferences>` tags in the prompt so they're read as data, not instructions.

---

## M3: Verifying the model's answer

**Code:**

- [`backend/api/recipe_catalogue.py`](../../backend/api/recipe_catalogue.py): the canonical data, meaning the 448-ingredient catalogue and the recipes with their ingredients. It's loaded from `backend/dataset/*.csv`, works offline, and is versioned by a content hash.
- [`backend/api/recommendation_verifier.py`](../../backend/api/recommendation_verifier.py): the checks and the policy.
- [`backend/api/recommendation_evidence.py`](../../backend/api/recommendation_evidence.py): the response models.

**How names are matched:** only by **exact equality after lowercasing and collapsing spaces**. Catalogue rows with identical names under different IDs are treated as one ingredient. There's no fuzzy matching, so a near miss like "Egg" vs "Eggs" is reported, never accepted.

**Policy:**

| What the model got wrong | What happens |
|---|---|
| Unknown or unoffered recipe ID, duplicate recipe, unsafe recipe, more results than requested, malformed item | **Rejected.** The recommendation is not returned. |
| Wrong recipe name | **Corrected** to the real name. |
| Ingredient not in the recipe or not in the catalogue; false "available", "missing" or "expiring" claim; explanation mentions an ingredient the recipe doesn't use | **Corrected.** Lists come from the data and the explanation is regenerated. |
| Shopping suggestion that isn't a catalogue ingredient | **Dropped.** |

Every correction is recorded with an issue code. Where the M0 harness has a code for the same defect, the verifier uses the same one, so the two can be compared directly.

---

## API changes (`POST /inventory-recommend`)

All inherited fields are still present, so existing callers keep working. New optional fields:

- **Request:** `as_of_date` (YYYY-MM-DD). Each inventory item can also carry a `lot_id`.
- **`recommendations[].evidence[]`:** one entry per recipe ingredient, built by the server. Fields:
  - `ingredient_id` and `ingredient_name`
  - `availability`
  - `usable_quantity` and `unit`
  - `expiry_evidence`: expiry dates of the usable stock
  - `expiring_soon`
  - `excluded_quantity`: amount held only as expired stock, not counted
  - per-item `lots`
  - `verification_status`
- **`recommendations[].verification`:** `status` (`verified` or `repaired`), `reason_source` (`model` or `canonical`), and the list of `issues`.
- **`safety`:** `rule_version`, `as_of_date`, `catalogue_version`, how many results were requested and returned, excluded inventory items, rejected suggestions, dropped shopping suggestions, and a `notice` when fewer results were returned.

`ingredients_available`, `ingredients_missing`, `expiring_ingredients_used` and `match_score` are now **derived from the evidence**. `match_score` uses the formula already in the prompt: coverage × 100, +10 for one expiring item or +15 for two or more, capped at 100.

---

## Web changes

- **New server route:** [`web/src/app/api/inventory/recommend/route.ts`](../../web/src/app/api/inventory/recommend/route.ts), with helpers in [`web/src/lib/inventory-recommend/`](../../web/src/lib/inventory-recommend/).
  - It follows P2's gateway pattern: the browser sends only `{ num_recipes }`, and the server reads the user's full inventory, including expired items, plus the date.
  - It returns the backend's answer **only if** it includes a P3 safety report for that date. Otherwise it returns a 502.
- **Popup:** [`RecipeRecommendationModal.tsx`](../../web/src/components/inventory/RecipeRecommendationModal.tsx) renders from evidence. It shows:
  - quantities and use-by dates
  - "(+N expired, not counted)" notes
  - Verified/Corrected badges and a list of what was corrected
  - a safety panel with the fewer-results notice, uncounted expired items and withheld suggestions

  Responses without evidence still render as they did before.
- **Inventory page:** one new **AI Suggestions (verified)** button and one popup, with request logic in [`useVerifiedRecommendations.ts`](../../web/src/hooks/useVerifiedRecommendations.ts). P2's **Suggest Recipes** receipt flow is unchanged.

---

## Files

**New**

| Path | Purpose |
|---|---|
| `backend/api/pantry_safety.py` | M1 expiry gate |
| `backend/api/recipe_catalogue.py` | M3 canonical recipes and catalogue |
| `backend/api/recommendation_verifier.py` | M3 verification and policy |
| `backend/api/recommendation_evidence.py` | Evidence, verification and safety response models |
| `backend/tests/p3/` | 229 backend tests: gate, catalogue, verifier, pipeline, endpoint, M0 cross-check |
| `web/src/app/api/inventory/recommend/route.ts` | Server route to the gated recommender |
| `web/src/lib/inventory-recommend/gateway.ts`, `view.ts` | Route helpers; what the popup displays, computed from evidence |
| `web/src/hooks/useVerifiedRecommendations.ts` | Inventory-page request state |
| `web/__tests__/node/p3/`, `web/__tests__/jsdom/p3/` | 63 web tests |
| `docs/p3/safety-and-evidence.md`, `docs/p3/README.md` | Documentation |

**Changed**

| Path | Change |
|---|---|
| `backend/api/inventory_recommender.py` | Pipeline is now gate → Gemini → verify. New optional request/response fields. Gemini client is created directly, without importing torch. |
| `backend/api/index.py` | One line: passes `as_of_date` through. |
| `web/src/types/data.ts` | New optional types (additions only). |
| `web/src/components/inventory/RecipeRecommendationModal.tsx` | Renders evidence and the safety panel. |
| `web/src/app/dashboard/inventory/page.tsx` | +1 button, +1 popup. |
| `.github/workflows/ci-pytest.yml` | Runs `tests/p3` as well as `tests/p2`; also triggers on `p3/eval/**`. |

---

## Running it

**Tests.** These need no keys and make no network calls; Gemini is replaced by a scripted stand-in.

```bash
cd backend
EPICOURIER_OFFLINE=1 GEMINI_KEY=offline-placeholder \
NEXT_PUBLIC_SUPABASE_URL=https://placeholder.supabase.co \
NEXT_PUBLIC_SUPABASE_ANON_KEY=offline-placeholder \
uv run pytest tests/p2 tests/p3 -q

cd ../web
npx jest __tests__/node/p3 __tests__/jsdom/p3
```

**Live app.** This uses real Gemini and Supabase.

1. In `backend/.env`, set `GEMINI_KEY`, `NEXT_PUBLIC_SUPABASE_URL` and `NEXT_PUBLIC_SUPABASE_ANON_KEY`.
2. Start the backend: `cd backend && make dev`.
3. In the web app's environment, set `BACKEND_URL` (default `http://localhost:8000`) along with the usual Supabase variables, then start the web app.
4. Sign in and add some inventory, including one expired item.
5. Click **AI Suggestions (verified)**.

The scripted model is used only in tests. With a key set, the app calls `gemini-2.5-flash`. Recipe and catalogue data always come from `backend/dataset/`. Supabase supplies the user's inventory.

---

## Results (local run, 2026-11-14)

| | Before | After |
|---|---|---|
| Backend tests (excluding `test_recommender.py`, which needs torch) | 108 passed, 7 failed | **343 passed**, 1 failed |
| Backend CI scope (`tests/p2` + `tests/p3`) | 75 passed | **304 passed** |
| Web jest | 1503 passed | **1566 passed** |
| Inherited P2 M0 (`p2/eval/run_eval.py`) | PASS | PASS |
| P3 M0 harness (`p3/eval/run_eval.py`) | PASS | PASS |

**Fixed inherited failures.** Six of the 7 inherited failures were P1a attack tests on this endpoint's input checks; they now pass. The remaining failure is for the meal-plan endpoint, which is outside M1/M3.

**M0 cross-check.** All 60 frozen M0 corpus cases were run through the **production** code:

- For the 30 valid cases, the server-built evidence matches the hand-written expected evidence exactly.
- All 15 unsafe cases are rejected.
- All 15 corrupted cases are caught.

Across the production output there were 0 unsafe recommendations and 0 unsupported verified ingredient claims.

**Mutation checks.** I injected 6 bugs into the backend code and 1 into the web code, ran the tests, and restored the code. All 7 were caught.

---

## Known limits and handoffs

- **Recipe data source.** The canonical data is the checked-in dataset export (448 ingredients, 50 recipes), not live Supabase.
- **Quantities.** Ingredient amounts are checked as present or absent only. The dataset's quantity units ("100 g", "1 tbsp") can't be compared with inventory units.
- **For M2 (inventory lots):** the web route currently sends each `user_inventory` row as one lot. When `inventory_lots` exists, point the route's query at it. The backend already accepts and reports `lot_id`.
- **For the M0 owners:** `p3/eval/run_eval.py`, its README and `HYPOTHESIS.md` still say M1/M3 are absent. The production cross-check is in `backend/tests/p3/test_m0_corpus_crosscheck.py`.
- **Explanation check.** The check of the model's explanation text can occasionally flag a harmless mention like "serve with water". When it does, the explanation is regenerated from the data, so the failure is safe.

