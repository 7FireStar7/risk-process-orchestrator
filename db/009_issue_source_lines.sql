-- Физические номера строк CSV для новых записей журнала.
ALTER TABLE public.validation_issue ADD COLUMN IF NOT EXISTS source_lines integer[];
