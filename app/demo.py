"""Offline simulation. No external tools, no project mutations."""

import json
import os
import sys
import time


def emit(**fields):
    print(json.dumps(fields, ensure_ascii=False), flush=True)


sys.stdin.read()
phase = os.environ["ALET_PHASE"]
name = os.environ["ALET_AGENT"]
emit(
    type="model_call",
    last_context_tokens={"freehand": 21600, "deepseek": 38250, "agy": 61800}[name],
    context_window=100000,
)
time.sleep(0.55)
if phase == "plan":
    text = json.dumps(
        {
            "steps": [
                {"agent": "deepseek", "stage": 1, "task": "Подготовить API", "files": ["src/api"]},
                {"agent": "agy", "stage": 1, "task": "Собрать интерфейс", "files": ["src/ui"]},
            ]
        },
        ensure_ascii=False,
    )
elif phase == "review":
    emit(type="tool_start", name="Проверяю совместимость (демо)")
    time.sleep(0.8)
    text = "Демо завершено. Оба отчёта получены. Реальные модели не запускались, файлы проекта не изменялись."
else:
    emit(type="tool_start", name="Анализ файлов (демо)")
    time.sleep(1)
    emit(type="text", delta="Проверяю совместимость изменений на примере тестов.")
    emit(
        type="tool_start",
        name="bash",
        args={"command": "make test", "description": "Запуск тестов (демо)"},
    )
    time.sleep(1)
    text = f"{name}: имитация работы завершена, отчёт передан."
emit(type="result", summary=text, status="done")
