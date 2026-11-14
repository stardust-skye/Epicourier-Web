# P3 M1 + M3: enforced expiry safety and catalogue-grounded evidence

**Scope:** the Gemini inventory recommender (`POST /inventory-recommend`) and its
web path (`POST /api/inventory/recommend`, the recommendation modal).
**Plan:** `p3_plan_version_zero` milestones M1 and M3.
**Not touched:** the P2 receipt-v1 scorer and the "Suggest Recipes" receipt flow.

## What changed, in one paragraph

Before: the expiry rule was one line of prompt text ("NEVER recommend recipes
that ONLY use EXPIRED items"), and Gemini's recipe ids, names, ingredient lists
and prose were returned to the user as supplied. After: a pure, deterministic
gate decides which recipes are safe *before* the model sees them and again
*after* it answers; every model proposal is checked against canonical recipe
and catalogue data; every ingredient fact in the response is rebuilt by the
server as structured `evidence`; and the web UI renders from that evidence.
The model can still choose and order recipes and write a reason. It can no
longer make a recipe safe, invent an ingredient, or change what the user holds.

## Where the code is

| Concern | Module | New / changed |
|---|---|---|
| M1 expiry gate (pure) | `backend/api/pantry_safety.py` | new |
| M3 canonical data (448-row catalogue, recipes) | `backend/api/recipe_catalogue.py` | new |
| M3 verifier and policy | `backend/api/recommendation_verifier.py` | new |
| Evidence / safety response models | `backend/api/recommendation_evidence.py` | new |
| Pipeline wiring | `backend/api/inventory_recommender.py` | changed: gate → model → verify |
| Endpoint | `backend/api/index.py` | one line: passes `as_of_date` |
| Web gateway | `web/src/app/api/inventory/recommend/route.ts`, `web/src/lib/inventory-recommend/gateway.ts` | new |
| Evidence view model | `web/src/lib/inventory-recommend/view.ts` | new |
| Modal | `web/src/components/inventory/RecipeRecommendationModal.tsx` | changed: renders evidence + safety panel |
| Inventory page | `web/src/app/dashboard/inventory/page.tsx` | +1 button, +1 modal mount |

## M1 rule `expiry-evidence-v1`

The same boundary as the receipt-v1 `isUsable` rule and the P3 M0 corpus.

1. A lot is **usable** on `as_of_date` iff it has no expiry date, or its expiry
   date is on or after `as_of_date`. Expiring today is usable today.
2. Expired stock contributes **zero** usable quantity.
3. An unreadable expiry date, or a quantity that is not a finite positive number,
   also contributes zero (fail closed).
4. Each recipe requirement is `available`, `insufficient`, `missing`,
   `expired_only` (only unusable stock would cover it) or `unverified_expiry`
   (as `expired_only`, and at least one of those lots has an unreadable date).
5. A recipe with any `expired_only` / `unverified_expiry` requirement is
   **ineligible**. It is not shown to the model and is rejected if proposed.
6. When fewer safe recipes survive than were requested, the response has fewer
   results and `safety.notice` says why. It is never padded.

`as_of_date` is a request field; if absent the server uses today in
`RECEIPT_TIME_ZONE` (default America/New_York), the P2 rule. The web gateway
always sends it from `asOfDate()`.

Inventory rows match a requirement by catalogue id, widened only to the exact
**alias group** — catalogue rows whose names are identical after case-folding
and whitespace collapse (the export has 20+ such duplicates, e.g. several
"Olive Oil" rows). "Egg" and "Eggs" are *not* aliases.

Requirement quantities are presence-based in production: the dataset's
`relative_unit_100` is in nutrition units ("100 g", "1 tbsp") that are not
comparable with inventory units. The gate supports explicit quantities and
units (`RecipeRequirement.required_quantity` / `unit`), which the M0 corpus uses.

## M3 verification policy

Gemini output is an untrusted proposal. Ingredient names resolve by **exact
normalised equality only** — through the recipe's canonical names, then the
user's own inventory row names, then the catalogue. A near miss is reported,
never upgraded to a verified identity.

| Finding | Action | Issue code |
|---|---|---|
| Recommendation not an object / no integer id | reject | `malformed_recommendation` |
| `recommendations` not a list | reject all | `malformed_response` |
| Recipe id not among the candidates supplied this request | reject (+ gate reason if known) | `unknown_recipe_id` |
| Same recipe twice | reject the later copy | `duplicate_recipe` |
| Expiry gate fails | reject | `expired_only_requirement` / `invalid_expiry_date` |
| More than requested | reject surplus | `exceeds_requested_count` |
| Wrong recipe name | repair: canonical name | `recipe_name_mismatch` |
| Listed ingredient not in the recipe / catalogue | repair | `ingredient_not_in_recipe` / `ingredient_not_in_catalogue` |
| Listed "available" but not, or "missing" but held | repair | `availability_status_mismatch` |
| Listed "expiring" but not expiring soon | repair | `expiring_claim_mismatch` |
| Reason prose names a catalogue ingredient the recipe doesn't use | repair | `reason_mentions_unlisted_ingredient` |
| Optional model `evidence` array wrong (qty, dates, names, duplicates, coverage) | repair | M0 harness codes (`usable_quantity_mismatch`, …) |
| Shopping suggestion not a catalogue name | drop | listed in `safety.dropped_shopping_suggestions` |

"Repair" means: lists, score and evidence are rebuilt from canonical data; any
ingredient-level issue also replaces the model's `reason` with a canonical one
(`verification.reason_source = "canonical"`); and `overall_reasoning` is
replaced whenever anything was rejected or repaired. Issue codes deliberately
reuse the M0 harness's names so the two can be compared.

## Response additions (backward compatible)

All inherited fields remain. New, optional fields:

- `recommendations[].evidence[]` — `ingredient_id`, `ingredient_name`,
  `availability`, `usable_quantity` (null if mixed units), `unit`,
  `expiry_evidence` (sorted usable dates), `expiring_soon`, `excluded_quantity`,
  `lots[]`, `verification_status`. Field names match the M0 corpus.
- `recommendations[].verification` — `status` (`verified` / `repaired`),
  `reason_source`, `issues[]`.
- `safety` — `rule_version`, `as_of_date`, `catalogue_version` (content hash of
  the dataset export), `requested`, `returned`, candidate counts,
  `excluded_lots[]`, `rejected[]`, `dropped_shopping_suggestions[]`, `notice`.

`ingredients_available`, `ingredients_missing`, `expiring_ingredients_used` and
`match_score` are still returned, but are now *derived from evidence*.
`match_score` follows the prompt's own published formula
(coverage × 100, +10 for one expiring item, +15 for two or more, capped at 100).

## Web path

P2 moved "Suggest Recipes" to a server gateway and left the Gemini modal
unmounted. P3 adds a separate **AI Suggestions (verified)** button that follows
the same pattern: the browser posts only `{ num_recipes }`; the server reads the
caller's full inventory (expired rows included, so the gate can see them) and
the date; and the answer is passed on **only if it carries a P3 safety report for
that date** — a backend without the gate is a 502, not a silent downgrade. The
modal renders lists, quantities, expiry dates and badges (Verified / Corrected)
from `evidence`, plus a safety panel (fewer-results notice, uncounted expired
stock, withheld suggestions). Responses without evidence still render as before.

## Evidence

All numbers are from local runs on 2026-11-14 (Windows, Python 3.10, Node via
`npm ci`). The backend command sets the same placeholder env vars as CI.

| Suite | Before (fork point) | After |
|---|---|---|
| Backend `tests/` (excl. `test_recommender.py`, needs torch) | 108 passed, 1 skipped, **7 failed** | **343 passed**, 1 skipped, 1 failed |
| Backend CI scope `tests/p2 tests/p3` | 75 passed (p2 only) | 304 passed (75 + 229) |
| New backend tests `tests/p3` | — | 229 |
| Web jest (all) | 1503 passed, 1 skipped | 1566 passed, 1 skipped |
| New web tests (`__tests__/node/p3`, `__tests__/jsdom/p3`) | — | 63 |
| Inherited M0 `p2/eval/run_eval.py` | PASS | PASS |
| P3 M0 harness `p3/eval/run_eval.py` | PASS | PASS |

The 7 inherited failures were P1a "attack" tests in `tests/sihao/` that CI never
ran. Six targeted this endpoint's input boundary (zero/negative/non-finite
quantity, oversized name/preferences, undelimited preferences) and now pass,
because a negative quantity would corrupt the gate's sums. The remaining one
(`test_attack_rejects_meal_goal_larger_than_4096_characters`) is the meal-plan
endpoint, outside M1/M3, and is left as inherited.

**Cross-check against the frozen M0 corpus**
(`backend/tests/p3/test_m0_corpus_crosscheck.py`): all 60 cases of
`p3/eval/corpus/cases.json` go through the *production* gate and verifier.
For the 30 valid cases the server-built evidence equals the hand-authored
evidence field for field; all 15 unsafe cases are rejected; all 15 corrupted
cases are caught with the same issue code as the harness (two by design differ:
missing model evidence is fine because the server writes evidence, and an
unreadable date fails closed in the gate). Over production output: 0 unsafe
recommendations, 0 unsupported verified assertions.

**Mutation checks** (inject a bug, run the suite, restore): expiry-today
boundary `>=`→`>`; gate always eligible; name-claim checks removed; unsupplied
recipe ids accepted; unsafe recipes shown to the model; invalid-date status
collapsed — 6/6 killed by `tests/p3`. Web: making the modal's "You have" list use
the model's array instead of evidence — killed by 5 tests.

Run them:

```bash
cd backend
EPICOURIER_OFFLINE=1 GEMINI_KEY=offline-placeholder \
NEXT_PUBLIC_SUPABASE_URL=https://placeholder.supabase.co \
NEXT_PUBLIC_SUPABASE_ANON_KEY=offline-placeholder \
uv run pytest tests/p2 tests/p3 -q
cd ../web && npx jest __tests__/node/p3 __tests__/jsdom/p3
```

## Known limits

- **Canonical source is the checked-in export** (`backend/dataset/*.csv`, 448
  ingredients, 50 recipes with ingredients), version-pinned by content hash. If
  Supabase diverges from the export, the recommender follows the export.
- **Quantities are presence-based** for real recipes (unit mismatch, above).
- **Lots:** the web gateway sends each `user_inventory` row as one lot
  (`lot_id` = row id). When M2's `inventory_lots` lands, point the gateway's
  query at it; the backend already accepts and reports `lot_id`.
- **Prose scan** looks for catalogue names (≥4 characters, word-bounded) that
  the recipe does not use. It can flag a legitimate aside ("serve with water"),
  in which case the reason is replaced by a canonical one — a safe failure.
- No live-Gemini numbers are claimed. All model behaviour in tests is scripted.
