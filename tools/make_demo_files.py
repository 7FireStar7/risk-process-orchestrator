"""Генератор синтетических тестовых CSV по реестру правил (rules/bb_load.yaml).

Данные вымышленные: ничего из настоящих выгрузок не используется, поэтому
папку demo_data/ безопасно коммитить в публичный репозиторий.

Для каждой таблицы создаются три файла:
  <таблица>__ok.csv       без проблем                          -> итог OK
  <таблица>__warning.csv  пустые необязательные значения       -> итог WARNING
  <таблица>__error.csv    пустой ключ и дубликат ключа         -> итог ERROR

Запуск:  python tools/make_demo_files.py [число_строк]
"""
import csv
import random
import sys
from datetime import datetime, timedelta
from pathlib import Path

import yaml

DATE_FMT = {"YYYY-MM-DD": "%Y-%m-%d", "YYYY-MM-DD HH:MI:SS": "%Y-%m-%d %H:%M:%S",
            "DD.MM.YYYY": "%d.%m.%Y", "DD.MM.YYYY H:MI": "%d.%m.%Y %H:%M", "YYYYMMDD": "%Y%m%d"}
BASE = datetime(2030, 1, 15, 12, 0, 0)   # вымышленная дата
MIN_ROWS = 12                              # столько строк нужно для вариантов warning и error


def value(col: dict, i: int, rnd: random.Random) -> str:
    t = col.get("type")
    if col.get("unique"):
        return str(900000 + i)
    if t == "integer":
        return str(rnd.randint(1, 60))
    if t == "number":
        return f"{rnd.uniform(0, 1000):.2f}"
    if t == "date":
        return (BASE + timedelta(days=rnd.randint(0, 90))).strftime(DATE_FMT[col["date_format"]])
    return f"{col['name']}_{rnd.randint(1, 20)}"


def build_rows(entry: dict, n: int, seed: int):
    rnd = random.Random(seed)
    cols = entry["columns"]
    header = [c["name"] for c in cols] + entry.get("presence_only", []) + entry.get("unclassified", [])
    rows = []
    for i in range(1, n + 1):
        row = {h: "x" for h in header}
        for c in cols:
            row[c["name"]] = value(c, i, rnd)
        rows.append(row)
    return header, rows


def write(path: Path, header: list, rows: list, fmt: dict):
    with open(path, "w", encoding=fmt["encoding"], newline="") as f:
        w = csv.writer(f, delimiter=fmt["delimiter"], quoting=csv.QUOTE_MINIMAL, lineterminator="\r\n")
        w.writerow(header)
        for r in rows:
            w.writerow([r[h] for h in header])


def make_variants(entry: dict, n: int, seed: int):
    """Возвращает (заголовок, {вариант: строки}) для ok, warning и error."""
    if n < MIN_ROWS:
        raise ValueError(f"Нужно не меньше {MIN_ROWS} строк")
    header, rows = build_rows(entry, n, seed)
    warn = [dict(r) for r in rows]
    soft = [c["name"] for c in entry["columns"] if c["severity"] == "WARNING" and not c.get("required_when")]
    for k in range(0, n, 3):                        # около трети строк с пустыми необязательными полями
        for name in soft[:3]:
            warn[k][name] = ""
    err = [dict(r) for r in rows]
    hard = [c["name"] for c in entry["columns"] if c["severity"] == "ERROR" and not c.get("unique")]
    keys = [c["name"] for c in entry["columns"] if c.get("unique")]
    for k in (3, 4, 5):                             # три строки без обязательного значения
        if hard:
            err[k][hard[0]] = ""
    if keys:                                        # дубликат ключа
        err[10][keys[0]] = err[9][keys[0]]
    return header, {"ok": rows, "warning": warn, "error": err}


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 200
    if n < MIN_ROWS:
        sys.exit(f"Нужно не меньше {MIN_ROWS} строк: в файлах с ошибками правятся строки с 4-й по 11-ю.")
    root = Path(__file__).resolve().parent.parent
    reg = yaml.safe_load(open(root / "rules" / "bb_load.yaml", encoding="utf-8"))
    out = root / "demo_data"
    out.mkdir(exist_ok=True)
    for table, entry in reg["tables"].items():
        header, variants = make_variants(entry, n, seed=sum(map(ord, table)))
        for name, rows in variants.items():
            write(out / f"{table}__{name}.csv", header, rows, entry["file_format"])
        print(f"{table}: 3 файла по {n} строк")


if __name__ == "__main__":
    main()
