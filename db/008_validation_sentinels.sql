-- Списки допустимых заглушек хранятся рядом с остальными правилами.
ALTER TABLE IF EXISTS bb_load.validation_rule ADD COLUMN IF NOT EXISTS sentinel_values jsonb;
ALTER TABLE IF EXISTS bi_load.validation_rule ADD COLUMN IF NOT EXISTS sentinel_values jsonb;
