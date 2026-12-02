import tempfile
from pathlib import Path

import yaml

from tools import make_demo_files as gen

ROOT = Path(__file__).resolve().parent.parent


def registry(service="bb_load"):
    with open(ROOT / "rules" / f"{service}.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


SERVICES = ("bb_load", "bi_load")


def rules_of(entry):
    """Правила в том виде, в каком их отдаёт таблица validation_rule."""
    rules = [dict(column=c["name"], severity=c["severity"], mode="VALUE") for c in entry["columns"]]
    rules += [dict(column=n, severity="WARNING", mode="PRESENCE_ONLY")
              for n in entry.get("presence_only", []) + entry.get("unclassified", [])]
    return rules


def make_file(table, n=50, variant="ok"):
    """Создаёт временный синтетический файл и возвращает (путь, заголовок, строки)."""
    entry = registry()["tables"][table]
    header, rows = gen.build_rows(entry, n, seed=1)
    path = Path(tempfile.mkdtemp()) / f"{table}__{variant}.csv"
    gen.write(path, header, rows, entry["file_format"])
    return path, header, rows


def write_raw(path, text):
    """Запись текста как есть: без превращения \n в \r\n (важно для Windows)."""
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def read_raw(path):
    with open(path, encoding="utf-8", newline="") as f:
        return f.read()
