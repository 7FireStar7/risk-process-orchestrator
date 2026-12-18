"""Формирование Excel-отчётов из журнала оркестратора."""

from datetime import datetime
from io import BytesIO

from xlsxwriter import Workbook

from dashboard import service_label

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
STATUS_COLORS = {
    "OK": ("#DCF1E2", "#205437"),
    "WARNING": ("#FFF0C9", "#694600"),
    "ERROR": ("#FCE2DE", "#842920"),
    "IN_PROGRESS": ("#E0EFF9", "#215477"),
    "NEW": ("#E8EEF1", "#40525B"),
    "PENDING": ("#E8EEF1", "#40525B"),
}


def _workbook(buffer):
    return Workbook(buffer, {
        "in_memory": True,
        "strings_to_formulas": False,
        "strings_to_urls": False,
        "remove_timezone": True,
    })


def _write_table(book, sheet, top, headings, widths, rows, status_column=None):
    header = book.add_format({
        "bold": True, "bg_color": "#E7EFF4", "font_color": "#18343E",
        "bottom": 1, "bottom_color": "#B9CCD7",
    })
    date = book.add_format({"num_format": "dd.mm.yyyy hh:mm:ss"})
    text = book.add_format({"text_wrap": True, "valign": "top"})
    statuses = {
        status: book.add_format({"bg_color": bg, "font_color": fg, "bold": True})
        for status, (bg, fg) in STATUS_COLORS.items()
    }
    sheet.write_row(top, 0, headings, header)
    sheet.set_row(top, 22)
    for column, width in enumerate(widths):
        sheet.set_column(column, column, width)
    for index, row in enumerate(rows, top + 1):
        for column, value in enumerate(row):
            if isinstance(value, datetime):
                cell_format = date
            elif column == status_column:
                cell_format = statuses.get(value, text)
            else:
                cell_format = text
            if isinstance(value, str):
                sheet.write_string(index, column, value, cell_format)
            else:
                sheet.write(index, column, value, cell_format)
    sheet.autofilter(top, 0, top + len(rows), len(headings) - 1)
    sheet.freeze_panes(top + 1, 0)


def _job_rows(params, steps):
    files = {
        (job["service"], job["table"]): job.get("file")
        for job in params.get("jobs", [])
    }
    counters = {key: {} for key in files}
    for _, service, step, _, _, read, loaded, rejected, _, table in steps:
        key = (service, table or params.get("table"))
        counters.setdefault(key, {})[step] = (read, loaded, rejected)
    missing = (None, None, None)
    return [
        (service_label(service), table, files.get((service, table), params.get("file")),
         values.get("read", missing)[0], values.get("load", missing)[1],
         values.get("stage", missing)[1], values.get("stage", missing)[2])
        for (service, table), values in counters.items()
    ]


def export_run(data):
    proc, steps, issues = data
    pid, status, created, started, finished, params = proc
    jobs = _job_rows(params or {}, steps)
    buffer = BytesIO()
    with _workbook(buffer) as book:
        summary = book.add_worksheet("Итог")
        label = book.add_format({"bold": True, "font_color": "#18343E"})
        date = book.add_format({"num_format": "dd.mm.yyyy hh:mm:ss"})
        title = book.add_format({"bold": True, "font_size": 18, "font_color": "#18343E"})
        summary.write(0, 0, "Отчёт по запуску", title)
        duration = round((finished - started).total_seconds() * 1000) if started and finished else None
        metadata = (
            ("process_id", str(pid)), ("Статус", status), ("Создан", created),
            ("Длительность, мс", duration), ("Заданий", len(jobs)), ("Проблем", len(issues)),
        )
        for row, (name, value) in enumerate(metadata, 2):
            summary.write(row, 0, name, label)
            summary.write(row, 1, value, date if isinstance(value, datetime) else None)
        if status in STATUS_COLORS:
            bg, fg = STATUS_COLORS[status]
            summary.write_string(3, 1, status, book.add_format({"bg_color": bg, "font_color": fg, "bold": True}))
        _write_table(book, summary, 10,
                     ("Сервис", "Таблица", "Файл", "Прочитано", "В raw", "В stg", "Отклонено"),
                     (32, 54, 60, 14, 12, 12, 15), jobs)

        step_sheet = book.add_worksheet("Шаги")
        step_rows = [(order, service_label(service), table, step, state, ms, read, loaded, rejected, message)
                     for order, service, step, state, ms, read, loaded, rejected, message, table in steps]
        _write_table(book, step_sheet, 0,
                     ("№", "Сервис", "Таблица", "Шаг", "Статус", "Время, мс", "Прочитано", "Загружено",
                      "Отклонено", "Сообщение"),
                     (6, 32, 54, 13, 18, 14, 14, 14, 15, 65), step_rows, status_column=4)

        issue_sheet = book.add_worksheet("Проблемы")
        if issues:
            issue_rows = [(service_label(service), table, step, column, kind, severity, bad, total)
                          for severity, step, column, kind, bad, total, table, service, *_ in issues]
            _write_table(book, issue_sheet, 0,
                         ("Сервис", "Таблица", "Шаг", "Столбец", "Тип", "Серьёзность", "Затронуто", "Всего строк"),
                         (32, 54, 13, 32, 24, 18, 14, 16), issue_rows, status_column=5)
        else:
            issue_sheet.write(0, 0, "Проблем не найдено")
    return buffer.getvalue()


def export_journal(runs):
    buffer = BytesIO()
    with _workbook(buffer) as book:
        rows = [(str(pid), created, status, duration, jobs, issues)
                for pid, status, created, _, duration, issues, jobs in runs]
        sheet = book.add_worksheet("Запуски")
        _write_table(book, sheet, 0, ("process_id", "Создан", "Статус", "Длительность, мс", "Заданий", "Проблем"),
                     (39, 23, 18, 21, 12, 12), rows, status_column=2)
    return buffer.getvalue()
