"""Запускает обработку CSV через тот же API, который использует оркестратор."""

import argparse
from contextlib import ExitStack
from pathlib import Path

import httpx


def main():
    parser = argparse.ArgumentParser(description="Запустить процесс загрузки по расписанию")
    parser.add_argument("files", metavar="CSV", nargs="+", type=Path)
    parser.add_argument("--url", default="http://127.0.0.1:8000", help="Адрес оркестратора")
    args = parser.parse_args()

    try:
        with ExitStack() as stack:
            files = [
                ("files", (path.name, stack.enter_context(path.open("rb")), "text/csv"))
                for path in args.files
            ]
            response = httpx.post(
                f"{args.url.rstrip('/')}/api/processes",
                files=files,
                data={"trigger_source": "SCHEDULE"},
                timeout=60,
            )
        response.raise_for_status()
    except httpx.HTTPStatusError as error:
        raise SystemExit(f"Оркестратор отклонил запуск ({error.response.status_code}): {error.response.text}") from None
    except (OSError, httpx.RequestError) as error:
        raise SystemExit(f"Запуск не отправлен: {error}") from None

    result = response.json()
    print(f"Процесс {result['process_id']}: {args.url.rstrip('/')}{result['page']}")


if __name__ == "__main__":
    main()
