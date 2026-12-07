"""Маршрутизация: какому сервису и какой таблице принадлежит файл (по processes.yaml).

Модуль не работает с базой и сетью, поэтому проверяется обычными тестами.
"""
import fnmatch
import os

import yaml

CONFIG_PATH = os.environ.get("PROCESS_CONFIG", "orchestrator/processes.yaml")
_cache = {}


def load_config(path=None) -> dict:
    """Читает конфигурацию процесса; перечитывает файл только при его изменении."""
    path = path or CONFIG_PATH
    mtime = os.path.getmtime(path)
    hit = _cache.get(path)
    if hit and hit[0] == mtime:
        return hit[1]
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f)
    _cache[path] = (mtime, data)
    return data


def patterns_of(pattern) -> list:
    """Шаблон имени файла может быть строкой или списком строк."""
    return list(pattern) if isinstance(pattern, (list, tuple)) else [pattern]


def service_url(svc: dict) -> str:
    return os.environ.get(svc.get("url_env") or "", "") or svc["default_url"]


def match_files(config: dict, names: list, *, keep_first: bool = False):
    """Сопоставляет имена файлов с таблицами.

    Возвращает (jobs, unmatched, ambiguous):
      jobs       список заданий {service, table, file_name, steps} в порядке из конфигурации;
      unmatched  файлы, для которых таблица не найдена;
      ambiguous  описания неоднозначностей (несколько таблиц у одного сервиса или два файла на одну таблицу).
    Один файл может подойти нескольким сервисам: тогда каждый сервис получает своё задание.
    При keep_first для каждой таблицы остаётся первый подходящий файл из списка.
    """
    services = config["services"]
    found, unmatched, ambiguous, seen = [], [], [], {}
    for name in names:
        low, matched = name.lower(), False
        for si, (sname, svc) in enumerate(services.items()):
            tables = list(svc["tables"].items())
            hits = [(ti, t) for ti, (t, pat) in enumerate(tables)
                    if any(fnmatch.fnmatch(low, x.lower()) for x in patterns_of(pat))]
            if not hits:
                continue
            matched = True
            if len(hits) > 1:
                ambiguous.append(f"{name}: подходит сразу несколько таблиц сервиса {sname} ("
                                 + ", ".join(t for _, t in hits) + ")")
                continue
            ti, table = hits[0]
            if (sname, table) in seen:
                if not keep_first:
                    ambiguous.append(f"{name}: для таблицы {table} уже выбран файл {seen[(sname, table)]}")
                continue
            seen[(sname, table)] = name
            found.append(((si, ti), dict(service=sname, table=table, file_name=name,
                                         steps=list(svc["steps"]))))
        if not matched:
            unmatched.append(name)
    found.sort(key=lambda x: x[0])
    return [job for _, job in found], unmatched, ambiguous


def problem_text(config: dict, unmatched: list, ambiguous: list) -> list:
    """Понятное описание проблем разбора имён файлов (список строк)."""
    lines = []
    if unmatched:
        lines.append("Не удалось определить таблицу по имени файла: " + ", ".join(unmatched))
        patterns = [f"{', '.join(patterns_of(pat))} ({sname}.{t})" for sname, svc in config["services"].items()
                    for t, pat in svc["tables"].items()]
        lines.append("Ожидаются имена вида: " + "; ".join(patterns))
    lines += ambiguous
    return lines
