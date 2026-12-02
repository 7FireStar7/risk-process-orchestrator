-- =====================================================================
-- 004_reset_demo.sql : сброс данных перед демонстрацией
-- Запускать в базе orchestrator (pgAdmin -> Query Tool).
-- Реестр правил (validation_rule) не трогается: он заново загружается из YAML
-- при каждом запуске. Таблицы raw_* и stg_* очищаются во всех схемах сервисов.
-- =====================================================================

-- ВАРИАНТ 1 (по умолчанию): очистить данные, структура остаётся.
DO $$
DECLARE
    r record;
BEGIN
    FOR r IN
        SELECT schemaname, tablename FROM pg_tables
        WHERE schemaname NOT IN ('pg_catalog', 'information_schema')
          AND (tablename LIKE 'raw\_%' OR tablename LIKE 'stg\_%')
    LOOP
        EXECUTE format('TRUNCATE TABLE %I.%I', r.schemaname, r.tablename);
    END LOOP;
    TRUNCATE TABLE process_run RESTART IDENTITY CASCADE;  -- вместе с step_run и validation_issue
END;
$$;

-- ВАРИАНТ 2: полностью убрать таблицы raw_* и stg_*, чтобы на демо было видно,
-- как они появляются в базе при запуске. Чтобы использовать, закомментируй
-- блок выше и раскомментируй блок ниже.
--
-- DO $$
-- DECLARE
--     r record;
-- BEGIN
--     FOR r IN
--         SELECT schemaname, tablename FROM pg_tables
--         WHERE schemaname NOT IN ('pg_catalog', 'information_schema')
--           AND (tablename LIKE 'raw\_%' OR tablename LIKE 'stg\_%')
--     LOOP
--         EXECUTE format('DROP TABLE %I.%I', r.schemaname, r.tablename);
--     END LOOP;
--     TRUNCATE TABLE process_run RESTART IDENTITY CASCADE;
-- END;
-- $$;
