
-- Inventory Lots + FEFO Migration

-- 1. Create inventory lots table
CREATE TABLE IF NOT EXISTS public.inventory_lots (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    inventory_id UUID NOT NULL
        REFERENCES public.user_inventory(id)
        ON DELETE CASCADE,

    quantity NUMERIC(10, 2) NOT NULL
        CHECK (quantity >= 0),

    expiration_date DATE,

    source TEXT NOT NULL DEFAULT 'manual'
        CHECK (source IN ('manual', 'legacy_backfill', 'adjustment')),

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 2. Index for FEFO ordering
CREATE INDEX IF NOT EXISTS idx_inventory_lots_fefo
ON public.inventory_lots (
    inventory_id,
    expiration_date ASC NULLS LAST,
    created_at ASC
);

-- 3. Prevent duplicate legacy backfill lots
CREATE UNIQUE INDEX IF NOT EXISTS idx_inventory_lots_legacy_backfill
ON public.inventory_lots (inventory_id)
WHERE source = 'legacy_backfill';

-- 4. Enable Row Level Security
ALTER TABLE public.inventory_lots ENABLE ROW LEVEL SECURITY;

-- 5. RLS policies
DROP POLICY IF EXISTS "Users can view their inventory lots"
ON public.inventory_lots;
CREATE POLICY "Users can view their inventory lots"
ON public.inventory_lots
FOR SELECT
TO authenticated
USING (
    EXISTS (
        SELECT 1
        FROM public.user_inventory ui
        WHERE ui.id = inventory_lots.inventory_id
        AND ui.user_id = auth.uid()
    )
);

DROP POLICY IF EXISTS "Users can insert their inventory lots"
ON public.inventory_lots;
CREATE POLICY "Users can insert their inventory lots"
ON public.inventory_lots
FOR INSERT
TO authenticated
WITH CHECK (
    EXISTS (
        SELECT 1
        FROM public.user_inventory ui
        WHERE ui.id = inventory_lots.inventory_id
        AND ui.user_id = auth.uid()
    )
);

DROP POLICY IF EXISTS "Users can update their inventory lots"
ON public.inventory_lots;
CREATE POLICY "Users can update their inventory lots"
ON public.inventory_lots
FOR UPDATE
TO authenticated
USING (
    EXISTS (
        SELECT 1
        FROM public.user_inventory ui
        WHERE ui.id = inventory_lots.inventory_id
        AND ui.user_id = auth.uid()
    )
)
WITH CHECK (
    EXISTS (
        SELECT 1
        FROM public.user_inventory ui
        WHERE ui.id = inventory_lots.inventory_id
        AND ui.user_id = auth.uid()
    )
);

DROP POLICY IF EXISTS "Users can delete their inventory lots"
ON public.inventory_lots;
CREATE POLICY "Users can delete their inventory lots"
ON public.inventory_lots
FOR DELETE
TO authenticated
USING (
    EXISTS (
        SELECT 1
        FROM public.user_inventory ui
        WHERE ui.id = inventory_lots.inventory_id
        AND ui.user_id = auth.uid()
    )
);

-- 6. Backfill existing inventory as one legacy lot per item
INSERT INTO public.inventory_lots (
    inventory_id,
    quantity,
    expiration_date,
    source
)
SELECT
    ui.id,
    ui.quantity,
    ui.expiration_date,
    'legacy_backfill'
FROM public.user_inventory ui
WHERE ui.quantity > 0
AND NOT EXISTS (
    SELECT 1
    FROM public.inventory_lots il
    WHERE il.inventory_id = ui.id
    AND il.source = 'legacy_backfill'
);

-- 7. Atomic FEFO consumption function
CREATE OR REPLACE FUNCTION public.consume_inventory_fefo(
    p_inventory_id UUID,
    p_quantity NUMERIC
)
RETURNS JSONB
LANGUAGE plpgsql
SECURITY INVOKER
SET search_path = public
AS $$
DECLARE
    v_user_id UUID;
    v_total NUMERIC;
    v_remaining NUMERIC;
    v_lot RECORD;
    v_take NUMERIC;
    v_allocations JSONB := '[]'::JSONB;
    v_next_expiration DATE;
BEGIN
    v_user_id := auth.uid();

    IF v_user_id IS NULL THEN
        RAISE EXCEPTION 'not_authenticated';
    END IF;

    IF p_quantity IS NULL OR p_quantity <= 0 THEN
        RAISE EXCEPTION 'invalid_quantity';
    END IF;

    -- Lock the aggregate inventory row
    PERFORM 1
    FROM public.user_inventory
    WHERE id = p_inventory_id
    AND user_id = v_user_id
    FOR UPDATE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'inventory_not_found';
    END IF;

    -- Confirm aggregate quantity matches lot totals
    SELECT COALESCE(SUM(quantity), 0)
    INTO v_total
    FROM public.inventory_lots
    WHERE inventory_id = p_inventory_id;

    SELECT quantity
    INTO v_remaining
    FROM public.user_inventory
    WHERE id = p_inventory_id;

    IF v_total <> v_remaining THEN
        RAISE EXCEPTION 'inventory_lot_total_mismatch';
    END IF;

    IF v_total < p_quantity THEN
        RAISE EXCEPTION 'insufficient_inventory';
    END IF;

    v_remaining := p_quantity;

    -- Consume earliest-expiring lots first
    FOR v_lot IN
        SELECT id, quantity, expiration_date
        FROM public.inventory_lots
        WHERE inventory_id = p_inventory_id
        AND quantity > 0
        ORDER BY
            expiration_date ASC NULLS LAST,
            created_at ASC,
            id ASC
        FOR UPDATE
    LOOP
        EXIT WHEN v_remaining <= 0;

        v_take := LEAST(v_lot.quantity, v_remaining);

        UPDATE public.inventory_lots
        SET
            quantity = quantity - v_take,
            updated_at = NOW()
        WHERE id = v_lot.id;

        v_allocations := v_allocations || jsonb_build_array(
            jsonb_build_object(
                'lot_id', v_lot.id,
                'quantity_consumed', v_take,
                'expiration_date', v_lot.expiration_date
            )
        );

        v_remaining := v_remaining - v_take;
    END LOOP;

    -- Update aggregate inventory quantity
    UPDATE public.user_inventory
    SET
        quantity = quantity - p_quantity,
        expiration_date = (
            SELECT MIN(expiration_date)
            FROM public.inventory_lots
            WHERE inventory_id = p_inventory_id
            AND quantity > 0
            AND expiration_date IS NOT NULL
        ),
        updated_at = NOW()
    WHERE id = p_inventory_id;

    RETURN jsonb_build_object(
        'consumed_quantity', p_quantity,
        'remaining_quantity', v_total - p_quantity,
        'allocations', v_allocations
    );
END;
$$;

-- 8. Restrict function execution
REVOKE ALL ON FUNCTION public.consume_inventory_fefo(UUID, NUMERIC)
FROM PUBLIC, anon;

GRANT EXECUTE ON FUNCTION public.consume_inventory_fefo(UUID, NUMERIC)
TO authenticated;


-- 9. Atomic inventory addition
-- Adds to the aggregate inventory and creates a separate lot
-- within the same database transaction.

CREATE OR REPLACE FUNCTION public.add_inventory_with_lot(
    p_ingredient_id INTEGER,
    p_quantity NUMERIC,
    p_unit TEXT DEFAULT NULL,
    p_location TEXT DEFAULT 'pantry',
    p_expiration_date DATE DEFAULT NULL,
    p_min_quantity NUMERIC DEFAULT NULL,
    p_notes TEXT DEFAULT NULL
)
RETURNS UUID
LANGUAGE plpgsql
SECURITY INVOKER
SET search_path = public
AS $$
DECLARE
    v_user_id UUID;
    v_inventory_id UUID;
BEGIN
    v_user_id := auth.uid();

    IF v_user_id IS NULL THEN
        RAISE EXCEPTION 'not_authenticated';
    END IF;

    IF p_quantity IS NULL OR p_quantity < 0 THEN
        RAISE EXCEPTION 'invalid_quantity';
    END IF;

    IF p_location NOT IN ('pantry', 'fridge', 'freezer', 'other') THEN
        RAISE EXCEPTION 'invalid_location';
    END IF;

    -- Insert a new aggregate item or add to the existing one.
    -- The unique constraint identifies the user's ingredient/location.
    INSERT INTO public.user_inventory (
        user_id,
        ingredient_id,
        quantity,
        unit,
        location,
        expiration_date,
        min_quantity,
        notes
    )
    VALUES (
        v_user_id,
        p_ingredient_id,
        p_quantity,
        p_unit,
        p_location,
        p_expiration_date,
        p_min_quantity,
        p_notes
    )
    ON CONFLICT (user_id, ingredient_id, location)
    DO UPDATE SET
        quantity = user_inventory.quantity + EXCLUDED.quantity,
        unit = COALESCE(EXCLUDED.unit, user_inventory.unit),
        min_quantity = COALESCE(EXCLUDED.min_quantity, user_inventory.min_quantity),
        notes = COALESCE(EXCLUDED.notes, user_inventory.notes),
        updated_at = NOW()
    RETURNING id INTO v_inventory_id;

    -- Create a separate lot for this batch.
    IF p_quantity > 0 THEN
        INSERT INTO public.inventory_lots (
            inventory_id,
            quantity,
            expiration_date,
            source
        )
        VALUES (
            v_inventory_id,
            p_quantity,
            p_expiration_date,
            'manual'
        );
    END IF;

    -- Keep aggregate expiration date aligned with the earliest
    -- non-null expiration date among remaining lots.
    UPDATE public.user_inventory
    SET expiration_date = (
        SELECT MIN(expiration_date)
        FROM public.inventory_lots
        WHERE inventory_id = v_inventory_id
          AND quantity > 0
          AND expiration_date IS NOT NULL
    )
    WHERE id = v_inventory_id;

    RETURN v_inventory_id;
END;
$$;

-- Restrict function execution to authenticated users.
REVOKE ALL ON FUNCTION public.add_inventory_with_lot(
    INTEGER, NUMERIC, TEXT, TEXT, DATE, NUMERIC, TEXT
) FROM PUBLIC, anon;

GRANT EXECUTE ON FUNCTION public.add_inventory_with_lot(
    INTEGER, NUMERIC, TEXT, TEXT, DATE, NUMERIC, TEXT
) TO authenticated;


-- Set aggregate inventory quantity while keeping lot quantities synchronized.

CREATE OR REPLACE FUNCTION public.set_inventory_quantity(
    p_inventory_id UUID,
    p_quantity NUMERIC,
    p_expiration_date DATE DEFAULT NULL
)
RETURNS VOID
LANGUAGE plpgsql
SECURITY INVOKER
SET search_path = public
AS $$
DECLARE
    v_user_id UUID;
    v_current_quantity NUMERIC;
    v_lot_total NUMERIC;
    v_difference NUMERIC;
    v_lot RECORD;
    v_take NUMERIC;
BEGIN
    v_user_id := auth.uid();

    IF v_user_id IS NULL THEN
        RAISE EXCEPTION 'not_authenticated';
    END IF;

    IF p_quantity IS NULL OR p_quantity < 0 THEN
        RAISE EXCEPTION 'invalid_quantity';
    END IF;

    SELECT quantity
    INTO v_current_quantity
    FROM public.user_inventory
    WHERE id = p_inventory_id
      AND user_id = v_user_id
    FOR UPDATE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'inventory_not_found';
    END IF;

    SELECT COALESCE(SUM(quantity), 0)
    INTO v_lot_total
    FROM public.inventory_lots
    WHERE inventory_id = p_inventory_id;

    IF v_lot_total <> v_current_quantity THEN
        RAISE EXCEPTION 'inventory_lot_total_mismatch';
    END IF;

    v_difference := p_quantity - v_current_quantity;

    IF v_difference > 0 THEN
        INSERT INTO public.inventory_lots (
            inventory_id, quantity, expiration_date, source
        )
        VALUES (
            p_inventory_id, v_difference, p_expiration_date, 'adjustment'
        );

    ELSIF v_difference < 0 THEN
        v_difference := ABS(v_difference);

        FOR v_lot IN
            SELECT id, quantity
            FROM public.inventory_lots
            WHERE inventory_id = p_inventory_id
              AND quantity > 0
            ORDER BY expiration_date ASC NULLS LAST, created_at ASC, id ASC
            FOR UPDATE
        LOOP
            EXIT WHEN v_difference <= 0;

            v_take := LEAST(v_lot.quantity, v_difference);

            UPDATE public.inventory_lots
            SET quantity = quantity - v_take,
                updated_at = NOW()
            WHERE id = v_lot.id;

            v_difference := v_difference - v_take;
        END LOOP;
    END IF;

    UPDATE public.user_inventory
    SET quantity = p_quantity,
        expiration_date = (
            SELECT MIN(expiration_date)
            FROM public.inventory_lots
            WHERE inventory_id = p_inventory_id
              AND quantity > 0
              AND expiration_date IS NOT NULL
        ),
        updated_at = NOW()
    WHERE id = p_inventory_id;
END;
$$;

REVOKE ALL ON FUNCTION public.set_inventory_quantity(UUID, NUMERIC, DATE)
FROM PUBLIC, anon;

GRANT EXECUTE ON FUNCTION public.set_inventory_quantity(UUID, NUMERIC, DATE)
TO authenticated;


