"""Сервис bi_load: тот же движок загрузки, что и у bb_load, но со своим реестром правил
(rules/bi_load.yaml), своей схемой в БД (bi_load) и своим портом.

Запуск:  uvicorn bi_load.api:app --port 8002
Swagger: http://localhost:8002/docs
"""
import os

os.environ["SERVICE_NAME"] = "bi_load"   # должно быть выполнено до импорта движка

from bb_load.api import app  # noqa: E402,F401