-- =====================================================================
-- 005_multi_table.sql : один процесс может обрабатывать несколько таблиц
-- Выполнить один раз в базе orchestrator после 001 и 003. Можно запускать повторно.
-- =====================================================================

-- В шаге хранится таблица, к которой он относится
ALTER TABLE step_run ADD COLUMN IF NOT EXISTS table_name text;

-- Уникальность шага теперь учитывает таблицу
ALTER TABLE step_run DROP CONSTRAINT IF EXISTS step_run_process_id_service_step_name_key;
ALTER TABLE step_run DROP CONSTRAINT IF EXISTS step_run_unique_step;
ALTER TABLE step_run ADD CONSTRAINT step_run_unique_step
    UNIQUE (process_id, service, table_name, step_name);

-- Представление для дашборда: добавлен столбец table_name (в конце списка)
CREATE OR REPLACE VIEW v_step_timeline AS
SELECT s.process_id,
       s.step_order,
       s.service,
       s.step_name,
       s.status,
       s.started_at,
       s.finished_at,
       round(extract(epoch FROM (s.finished_at - s.started_at)) * 1000)::int AS duration_ms,
       s.rows_read,
       s.rows_loaded,
       s.rows_rejected,
       s.message,
       s.table_name
FROM step_run s;
