"""Тесты не требуют базы данных. Если psycopg не установлен, подставляются заглушки."""
import sys
import types

try:
    import psycopg  # noqa: F401
except ImportError:
    def _mod(name, **kw):
        m = types.ModuleType(name)
        m.__dict__.update(kw)
        sys.modules[name] = m
        return m

    class _C:
        def __init__(self, t=""):
            self.t = t

        def format(self, *a, **k):
            return self

        def join(self, x):
            return self

    _p = _mod("psycopg")
    _p.sql = _mod("psycopg.sql", SQL=_C, Identifier=lambda *a: a, Literal=lambda x: x)
    _mod("psycopg.types")
    _mod("psycopg.types.json", Jsonb=lambda x: x)
    _mod("psycopg.conninfo", make_conninfo=lambda **k: "")
