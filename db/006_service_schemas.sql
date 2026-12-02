-- =====================================================================
-- 006_service_schemas.sql : у каждого сервиса своя схема в БД
-- Выполнить один раз в базе orchestrator после 005. Можно запускать повторно.
--
-- В схеме сервиса лежат его validation_rule, raw_* и stg_*. Так одноимённые таблицы
-- разных сервисов (например, cbonds_tradings_stocks у bb_load и bi_load) не пересекаются.
-- Таблицы оркестратора (process_run, step_run, validation_issue) остаются в схеме public.
--
-- Существующие данные bb_load переносятся в схему bb_load без потерь.
-- Схема bi_load и её таблицы создаются сервисом при первом запуске.
-- =====================================================================

CREATE SCHEMA IF NOT EXISTS bb_load;
CREATE SCHEMA IF NOT EXISTS bi_load;

DO $$
DECLARE
    t text;
BEGIN
    FOR t IN
        SELECT tablename FROM pg_tables
        WHERE schemaname = 'public'
          AND (tablename LIKE 'raw\_%' OR tablename LIKE 'stg\_%' OR tablename = 'validation_rule')
    LOOP
        EXECUTE format('ALTER TABLE public.%I SET SCHEMA bb_load', t);
    END LOOP;
END;
$$;
