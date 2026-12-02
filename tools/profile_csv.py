"""Профилирование CSV-файла и черновик блока для реестра правил.

Запуск:  python tools/profile_csv.py data/olb_rtscontract_202610211743.csv
         python tools/profile_csv.py файл.csv --table calypso_trade --out rules/draft_calypso_trade.yaml

Что делает: определяет кодировку и разделитель, считает по каждому столбцу долю пустых значений,
число уникальных, тип (integer, number, date, text) и формат дат; печатает отчёт и сохраняет
черновик блока таблицы в формате rules/<сервис>.yaml. Черновик нужно проверить глазами:
серьёзность ERROR для обязательных столбцов задаётся по описанию данных, а не по выборке.
Работает без базы данных и без сторонних библиотек, кроме PyYAML.
"""
import argparse
import csv
import io
import re
import sys
from collections import Counter
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from bb_load.reader import read_file  # noqa: E402

NULLS = ("", "None")
MIN_ROWS_FOR_CONSTANT = 100   # на меньшей выборке «константа» ничего не доказывает: столбец остаётся в проверяемых
DELIMITERS = [";", "$", "\t", "|", ","]
ENCODINGS = ["utf-8-sig", "utf-8", "cp1251"]
DATE_PATTERNS = [   # формат -> регулярка (те же форматы, что умеет раскладка); YYYYMMDD всегда последний
    ("YYYY-MM-DD HH:MI:SS.MS", re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{1,6}$")),
    ("YYYY-MM-DDTHH:MI:SS", re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$")),
    ("YYYY-MM-DD HH:MI:SS", re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")),
    ("YYYY-MM-DD", re.compile(r"^\d{4}-\d{2}-\d{2}$")),
    ("DD.MM.YYYY H:MI", re.compile(r"^\d{2}\.\d{2}\.\d{4} \d{1,2}:\d{2}$")),
    ("DD.MM.YYYY", re.compile(r"^\d{2}\.\d{2}\.\d{4}$")),
    ("YYYYMMDD", re.compile(r"^\d{8}$")),
]


def detect_encoding(path: Path) -> str:
    raw = path.read_bytes()[:200000]
    for enc in ENCODINGS:
        try:
            raw.decode(enc)
            return "utf-8" if enc == "utf-8-sig" else enc
        except UnicodeDecodeError:
            continue
    return "utf-8"


def detect_delimiter(path: Path, encoding: str) -> str:
    """Разделитель определяется по заголовку: названия столбцов не содержат разделителей,
    поэтому в первой строке чаще всего встречается именно он."""
    with open(path, encoding=encoding, newline="", errors="replace") as f:
        lines = [next(f, "") for _ in range(60)]
    first = next((l for l in lines if l.strip().strip(";")), "")
    counts = {d: first.count(d) for d in DELIMITERS}
    best = max(DELIMITERS, key=lambda d: (counts[d], -DELIMITERS.index(d)))
    if counts[best] >= 1:
        return best
    return ";"


def table_from_name(path: Path) -> str:
    stem = path.stem
    m = re.match(r"^(.*?)_(\d{8,14})(?:_.*)?$", stem) or re.match(r"^(.*?)__(ok|warning|error)$", stem)
    return m.group(1) if m else stem


def shape(value: str) -> str:
    return re.sub(r"\d", "9", value)


def infer_type(values: list):
    """(тип, формат даты или None, замечание или None) по непустым значениям."""
    if not values:
        return "text", None, None
    if all(re.fullmatch(r"-?\d+", v) for v in values):
        # восьмизначные числа могут быть датой YYYYMMDD
        if all(DATE_PATTERNS[-1][1].match(v) for v in values) and len({len(v) for v in values}) == 1 \
                and all(1900 <= int(v[:4]) <= 2100 and 1 <= int(v[4:6]) <= 12 for v in values):
            return "date", "YYYYMMDD", None
        return "integer", None, None
    if all(re.fullmatch(r"-?\d+(\.\d+)?", v) for v in values):
        return "number", None, None
    if all(re.fullmatch(r"-?\d+(,\d+)?", v) for v in values):
        return "text", None, "числа с запятой как десятичным разделителем: нужна поддержка"
    for name, rx in DATE_PATTERNS[:-1]:
        if all(rx.match(v) for v in values):
            return "date", name, None
    shapes = Counter(shape(v) for v in values)
    if all(re.search(r"\d{2,4}[-.]\d{2}[-.]\d{2,4}", v) for v in values):
        top = ", ".join(f"{s} ({c})" for s, c in shapes.most_common(3))
        return "text", None, f"похоже на дату, но формат не поддерживается или смешан: {top}"
    return "text", None, None


def profile(path: Path, table: str, delimiter=None):
    encoding = detect_encoding(path)
    delimiter = delimiter or detect_delimiter(path, encoding)
    with open(path, encoding=encoding, newline="", errors="replace") as f:
        first = next((l for l in f if l.strip().strip(";")), "")
    # число столбцов по заголовку: позволяет распознать испорченные («обёрнутые») файлы
    fmt = dict(delimiter=delimiter, encoding=encoding, expected_columns=first.count(delimiter) + 1,
               allow_wrapped_fallback=True)
    res = read_file(str(path), fmt)
    cols = []
    for i, name in enumerate(res.header):
        raw = [r[i] for r in res.rows]
        values = [v.strip() for v in raw if v.strip() not in NULLS]
        typ, date_fmt, note = infer_type(values)
        cols.append(dict(name=name, empty=len(raw) - len(values), total=len(raw), unique=len(set(values)),
                         type=typ, date_format=date_fmt, note=note, example=values[0] if values else ""))
    return res, fmt, cols


def suspicious_delimiter(path: Path, fmt: dict, n_columns: int):
    """Если другой разделитель встречается в заголовке намного чаще, чем найдено столбцов."""
    with open(path, encoding=fmt["encoding"], newline="", errors="replace") as f:
        first = f.readline()
    for d in DELIMITERS:
        if d != fmt["delimiter"] and first.count(d) >= 5 and first.count(d) + 1 > 2 * n_columns:
            return d, first.count(d)
    return None


def build_entry(res, fmt, cols, table):
    described, presence = [], []
    key_found = False
    for c in cols:
        constant = c["unique"] <= 1 and c["total"] >= MIN_ROWS_FOR_CONSTANT
        if c["empty"] == c["total"] or constant:
            presence.append(c["name"])            # пустой или константный столбец: достаточно проверять наличие
            continue
        d = dict(name=c["name"], severity="WARNING", type=c["type"])
        if c["date_format"]:
            d["date_format"] = c["date_format"]
        is_key = (not key_found and c["empty"] == 0 and c["unique"] == c["total"]
                  and (re.search(r"(^|_)(id|key)$", c["name"], re.I) or c["type"] == "integer"))
        if is_key:
            d.update(severity="ERROR", unique=True)
            key_found = True
        if c["note"]:
            d["note"] = c["note"]
        elif c["unique"] <= 1 and c["total"] > 1:
            d["note"] = f"в выборке из {c['total']} строк значение одно: проверить на большем файле"
        described.append(d)
    ff = dict(delimiter=fmt["delimiter"], encoding=fmt["encoding"], header=True, skip_empty_lines=True,
              expected_columns=len(res.header), allow_wrapped_fallback=(res.mode == "wrapped"))
    return dict(source=table.split("_")[0], file_format=ff, columns=described, presence_only=presence)


def print_report(path, table, res, fmt, cols):
    print(f"\nФайл: {path.name}   таблица: {table}")
    print(f"Кодировка: {fmt['encoding']}   разделитель: {fmt['delimiter']!r}   режим чтения: {res.mode}")
    print(f"Столбцов: {len(res.header)}   строк данных: {len(res.rows)}   "
          f"пустых строк: {res.lines_blank}   битых: {res.rows_bad_length}\n")
    print(f"{'столбец':30}{'пусто':>8}{'уник.':>8}  {'тип':8}{'формат даты':22}пример")
    for c in cols:
        pct = f"{c['empty'] * 100 // max(c['total'], 1)}%"
        print(f"{c['name'][:29]:30}{pct:>8}{c['unique']:>8}  {c['type']:8}{(c['date_format'] or ''):22}{c['example'][:26]}")
    suspicious = suspicious_delimiter(path, fmt, len(res.header))
    if suspicious:
        print(f"\nВНИМАНИЕ: в первой строке {suspicious[1]} символов {suspicious[0]!r}, а файл разобран на "
              f"{len(res.header)} столбцов. Возможно, файл пересохранён в другой программе и испорчен, "
              f"или разделитель определён неверно. Попробуйте: --delimiter \"{suspicious[0]}\"")
    problems = [c for c in cols if c["note"]]
    if problems:
        print("\nНа что обратить внимание:")
        for c in problems:
            print(f"  {c['name']}: {c['note']}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file")
    ap.add_argument("--table", help="название таблицы (по умолчанию берётся из имени файла)")
    ap.add_argument("--out", help="куда сохранить черновик блока таблицы (YAML)")
    ap.add_argument("--delimiter", help="разделитель, если определился неверно (например \"$\")")
    a = ap.parse_args()
    path = Path(a.file)
    table = a.table or table_from_name(path)
    res, fmt, cols = profile(path, table, a.delimiter)
    print_report(path, table, res, fmt, cols)
    entry = build_entry(res, fmt, cols, table)
    out = Path(a.out) if a.out else path.with_name(f"{table}.draft.yaml")
    with open(out, "w", encoding="utf-8") as f:
        yaml.safe_dump({"tables": {table: entry}}, f, allow_unicode=True, sort_keys=False, width=120)
    print(f"\nЧерновик блока для реестра: {out}")
    print(f"Столбцов к проверке по значениям: {len(entry['columns'])}, только наличие: {len(entry['presence_only'])}")
    print("Дальше: проверить серьёзность (ERROR для обязательных столбцов), вставить блок в rules/<сервис>.yaml")
    print(f'и добавить в orchestrator/processes.yaml:   {table}: "{table}_*.csv"')


if __name__ == "__main__":
    main()
