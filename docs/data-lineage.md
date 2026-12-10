# Data Lineage: как связаны данные

Документ описывает, как по одному идентификатору процесса (`process_id`) проследить путь данных от загруженного файла до строки в чистой таблице и найти все связанные записи: шаги, время, проблемы.

## Три уровня связывания

| Уровень | Что связывается | Чем связано |
|---|---|---|
| Процесс | запуск, его шаги, найденные проблемы | `process_id` в `process_run`, `step_run`, `validation_issue` |
| Данные | исходная копия файла и чистая таблица | `process_id` и `row_num` в `raw_*` и `stg_*` |
| Вызовы | оркестратор и сервис | заголовок `X-Correlation-ID`, запись в журнале сервиса |

## Схема

```mermaid
flowchart LR
    U["CSV с дашборда или из API"] --> O["Оркестратор создаёт process_id"]
    O --> I["incoming/process_id__имя.csv"]
    O -- "X-Correlation-ID" --> BB["bb_load"]
    O -- "X-Correlation-ID" --> BI["bi_load"]
    I --> BB
    I --> BI
    BB --> RBB[("bb_load.raw_*")] --> SBB[("bb_load.stg_*")]
    BI --> RBI[("bi_load.raw_*")] --> SBI[("bi_load.stg_*")]
    O --> PR[("public.process_run")]
    PR --> SR[("public.step_run")]
    SR --> VI[("public.validation_issue")]
```

На схеме показан файл, который нужен обоим сервисам. Для остальных файлов оркестратор выбирает сервис по маршруту в `processes.yaml`.

## Ключи связывания

| Ключ | Где живёт | Как создаётся |
|---|---|---|
| `process_id` (uuid) | `process_run`, `step_run`, `validation_issue`, `raw_*`, `stg_*`, имя файла в `incoming/`, журнал сервиса | оркестратор создаёт при запуске (`gen_random_uuid()` в PostgreSQL) и передаёт сервису в заголовке |
| `row_num` | `raw_*`, `stg_*` | порядковый номер принятой CSV-записи после разбора. Пустые и отброшенные записи пропускаются. Связывает строки `stg_*` с `raw_*` внутри задания |
| `step_id` | `step_run`, `validation_issue` | связывает проблему с шагом, на котором она найдена |
| `table_name` | `step_run`, `validation_issue` | какой таблице принадлежит шаг или проблема; один `process_id` может охватывать несколько таблиц |

## Что переносится из файла в чистую таблицу

Исходный загруженный CSV хранится в `incoming/`. В `raw_*` попадают все столбцы записей, принятых при разборе CSV, со значениями в виде текста. Запасной разбор может снять внешнюю обёртку и одиночные кавычки. В `stg_*` попадают столбцы с правилами проверки значений из реестра соответствующего сервиса. Столбцы с проверкой присутствия остаются в `raw_*`.

Ниже приведено покрытие реестра `bb_load`. Реестр `bi_load` описывает 13 таблиц, у 12 из них правила помечены как черновые.

| Таблица | Источник | Разделитель | Столбцов в файле | В `stg_*` | Только наличие | Ключ |
|---|---|---|---|---|---|---|
| `cbonds_tradings_stocks` | cbonds | `$` | 47 | 17 | 30 | `id` |
| `olb_rtsposition` | olb | `;` | 19 | 18 | 1 | `key` |
| `olb_rtsclients` | olb | `;` | 27 | 25 | 2 | `key` |
| `olb_rtscontract` | olb | `;` | 40 | 25 | 15 | `key` |
| `olb_rtsparameters` | olb | `;` | 27 | 16 | 11 | `key` |

Таблицы `raw_*`, `stg_*` и `validation_rule` каждого сервиса лежат в его **собственной схеме** PostgreSQL (`bb_load`, `bi_load`). Поэтому одноимённые таблицы разных сервисов (например, `cbonds_tradings_stocks`) не пересекаются: `bb_load.raw_cbonds_tradings_stocks` и `bi_load.raw_cbonds_tradings_stocks`. Таблицы оркестратора (`process_run`, `step_run`, `validation_issue`) остаются в схеме `public`.

Преобразования на пути `raw_*` → `stg_*`:

| Что | Результат |
|---|---|
| пустое значение и слово `None` | `NULL` |
| числа и даты | настоящие типы (`bigint`, `numeric`, `date`, `timestamp`) по реестру |
| значение не подходит по типу в столбце `WARNING` | `NULL`, проблема записана |
| пустое или неверное значение в столбце `ERROR` | строка в `stg_*` не попадает |
| полностью совпадающие CSV-записи | в `raw_*` сохраняются все копии, на проверки и раскладку идёт первая |
| повторяющееся значение поля с `unique: true` | раскладка учитывает только первую строку с этим значением |
| совпадающий ключ из `compare_keys` в различающихся строках | строки проходят обычные проверки, а в карточке запуска видно, какие поля различаются |

## Как проследить данные: запросы

Подставьте нужный `process_id` вместо `'...'`.

Шаги запуска со временем:
```sql
SELECT * FROM v_step_timeline WHERE process_id = '...' ORDER BY step_order;
```

Найденные проблемы:
```sql
SELECT s.service, i.table_name, s.step_name,
       i.column_name, i.severity, i.issue_type, i.rows_bad, i.rows_total
FROM public.validation_issue i
LEFT JOIN public.step_run s ON s.step_id = i.step_id
WHERE i.process_id = '...';
```

Какие файлы и таблицы входят в процесс:
```sql
SELECT j->>'service' AS service, j->>'table' AS table_name, j->>'file' AS file_name
FROM process_run, jsonb_array_elements(params->'jobs') AS j
WHERE process_id = '...';
```

Счётчики и статус по сервису, таблице и шагу:
```sql
SELECT service, table_name, step_name, status, duration_ms, rows_loaded, rows_rejected
FROM v_step_timeline WHERE process_id = '...' ORDER BY step_order;
```

Строка чистой таблицы и её исходная запись:
```sql
SELECT s.row_num, s.isin AS isin_stg, r.isin AS isin_raw
FROM bb_load.stg_cbonds_tradings_stocks s
JOIN bb_load.raw_cbonds_tradings_stocks r USING (process_id, row_num)
WHERE s.process_id = '...'
ORDER BY s.row_num LIMIT 10;
```

Строки, которые не попали в чистую таблицу:
```sql
SELECT r.row_num, r.id, r.isin
FROM bb_load.raw_cbonds_tradings_stocks r
LEFT JOIN bb_load.stg_cbonds_tradings_stocks s USING (process_id, row_num)
WHERE r.process_id = '...' AND s.row_num IS NULL;
```

Вся цепочка запуска одним ответом: `GET /api/processes/{process_id}` в оркестраторе (Swagger на `/docs`).

## Сквозной идентификатор между сервисами

1. Оркестратор создаёт запись в `process_run` и получает `process_id`.
2. Каждый вызов сервиса содержит заголовок `X-Correlation-ID: <process_id>`.
3. Сервис записывает идентификатор в журнал (`[process_id] шаг=... таблица=...`) и возвращает его в заголовке ответа.
4. Оркестратор сверяет возвращённый идентификатор; при несовпадении шаг получает `ERROR`.
5. Сервис записывает `process_id` в каждую строку `raw_*` и `stg_*`.

## Общий источник в двух сервисах

Таблица `cbonds_tradings_stocks` нужна и `bb_load`, и `bi_load`. Каждый сервис загружает свою копию в собственную схему под тем же `process_id`. Путь каждой копии можно проследить в её схеме.

## Сверка по process_id

`python -m tools.reconcile PROCESS_ID --sample-size 5` из корня проекта сверяет каждый CSV процесса с `raw_*` и `stg_*`. Отчёт показывает количество строк после разбора, отброшенных строк, значения `NULL` по столбцам `stg` и число расхождений в выборках CSV ↔ raw и raw ↔ stg. В отчёт попадают счётчики, а исходные значения остаются в файлах и БД.

Сверке нужен сохранённый CSV и актуальный для запуска реестр правил. При отсутствии файла или незавершённом шаге команда показывает неполную сверку. При расхождениях или неполной сверке она завершится с ненулевым кодом.

Коды контрагентов в `calypso_live_trades` и `inn` в `rudata_ratingshistory` хранятся как текст. Миграция `007` восстанавливает ведущие нули в уже загруженных строках по паре `process_id` и `row_num`, если исходная строка сохранилась в `raw`. При её отсутствии сохраняется доступное числовое значение в текстовом виде.

## Ограничения

- Lineage на уровне **столбцов** задан реестром (какие столбцы файла попадают в `stg_*`), но не хранится отдельной таблицей в БД.
- Происхождение файла до загрузки (какая внешняя система его выгрузила) не отслеживается: известно только имя загруженного файла.
