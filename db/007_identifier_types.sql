-- Перевод кодов bi_load в text. Выполнить после 006 при остановленных сервисах.
-- В старых строках восстанавливаем исходное значение по process_id и row_num, если raw доступен.
-- Если raw отсутствует, сохраняем имеющееся числовое значение в текстовом виде.
DO $$
DECLARE
    target record;
BEGIN
    FOR target IN SELECT * FROM (VALUES
        ('calypso_live_trades', 'counterparty_attribute_inn'),
        ('calypso_live_trades', 'counterparty_attribute_siebel_code'),
        ('calypso_live_trades', 'counterparty_attribute_ogress_code'),
        ('rudata_ratingshistory', 'inn')
    ) AS targets(tab, col)
    LOOP
        IF NOT EXISTS (
            SELECT 1 FROM information_schema.columns
            WHERE table_schema = 'bi_load'
              AND table_name = 'stg_' || target.tab AND column_name = target.col
              AND data_type = 'bigint'
        ) THEN
            CONTINUE;
        END IF;

        EXECUTE format('ALTER TABLE bi_load.%I ALTER COLUMN %I TYPE text USING %I::text',
                       'stg_' || target.tab, target.col, target.col);

        IF EXISTS (
            SELECT 1 FROM information_schema.columns
            WHERE table_schema = 'bi_load'
              AND table_name = 'raw_' || target.tab AND column_name = target.col
        ) THEN
            EXECUTE format(
                'UPDATE bi_load.%I AS s
                 SET %I = nullif(nullif(btrim(r.%I), ''''), ''None'')
                 FROM bi_load.%I AS r
                 WHERE r.process_id = s.process_id AND r.row_num = s.row_num',
                'stg_' || target.tab, target.col, target.col, 'raw_' || target.tab
            );
        END IF;
    END LOOP;
END;
$$;
