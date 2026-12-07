"""Дождаться, когда локальные сервисы начнут принимать соединения."""

import socket
import time


def main():
    pending = {8000, 8001, 8002}
    deadline = time.monotonic() + 15
    while pending and time.monotonic() < deadline:
        for port in tuple(pending):
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.15):
                    pending.remove(port)
            except OSError:
                continue
        if pending:
            time.sleep(0.1)
    if pending:
        print("Still waiting for ports:", ", ".join(map(str, sorted(pending))))
    return int(bool(pending))


if __name__ == "__main__":
    raise SystemExit(main())
