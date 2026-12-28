import os
import shutil
import time

from .profiles import catalog, login
from .store import CONFIG, PHASES, STATES, clip

COMMANDS = {
    "add": "добавить агента",
    "clone": "создать копии агента",
    "model": "сменить модель",
    "context": "лимит индикатора контекста",
    "login": "войти через родной CLI",
    "remove": "убрать агента",
    "team": "показать команду",
    "lead": "выбрать ведущего",
    "role": "назначить роль",
    "off": "отключить агента",
    "on": "включить агента",
    "clear": "убрать всех агентов",
    "save": "сохранить состав",
    "load": "загрузить состав",
    "presets": "сохранённые составы",
    "sources": "доступные подключения",
    "models": "каталог моделей",
    "new": "новая сессия",
    "sessions": "история сессий",
    "switch": "открыть сессию",
    "jobs": "задания",
    "show": "этапы задания",
    "log": "лента задания или вся сессия",
    "note": "уточнить задание",
    "pause": "пауза проекта",
    "resume": "возобновить очередь",
    "cancel": "отменить задание",
    "retry": "повторить шаг",
    "accept": "принять готовые файлы",
    "config": "расположение файлов",
    "help": "помощь",
    "quit": "отключиться",
}
HELP = """alet   /   Agent tool from Let
  /add                    выбрать CLI и модель · первый агент становится ведущим
  /login                  авторизоваться через встроенный вход CLI
  /add freehand default   быстро добавить с моделью по умолчанию
  /add opencode ID dev    выбрать источник, ID модели и своё имя
  /clone deepseek 2       добавить 2 копии агента с той же моделью и ролью
  /model [агент]          выбрать другую модель · default сбрасывает выбор
  /context имя N          индикатор: размер окна в токенах или auto
  /role имя текст         назначить роль для распределения задач
  /remove имя   /clear    убрать одного агента / всех, не удаляя переписку
  /save web   /load web   сохранить или заменить состав · /presets — список
  /new [имя]  /sessions   новая сессия / открыть старую · запуск alet -c для возврата
  F5                      сводка → действия → команды
ЗАДАНИЯ
  текст                   ведущий распределит работу и проверит результат
  @имя текст              поручить одному агенту без планирования
  /jobs                   список заданий
  /show N                 этапы задания, исполнители и статус
  /log [N]                открыть ленту задания или общую ленту
  /note N текст           уточнение для следующих шагов и alet inbox
  /cancel N               остановить задание без отката файлов
  /retry N [имя]          повторить неудачные шаги, можно заменить агента
  /accept N имя           принять файлы ошибочного шага без повтора
  /pause   /resume        не начинать новые шаги / продолжить
КОМАНДА
  /team                   состояние и роли всех агентов
  /on имя   /off имя      включить / отключить агента в этом проекте
  /lead имя               выбрать ведущего новых заданий
  /config                 пути к проекту, конфигурации и данным
КОНСОЛЬ
  F1 помощь   F2 лента   F3 задания   F4 команда   F6 мышь вкл/выкл
  Колесо или PgUp/Dn прокрутка   Ctrl+↑↓ по строке   Ctrl+Home/End начало/конец
  ↑ ↓ история   Esc лента   Ctrl+C очистить   Ctrl+D или /quit отключиться"""


def stamp(when):
    return time.strftime("%H:%M:%S", time.localtime(when))


def team_lines(board):
    agents = board.agents
    if not agents:
        yield "Команда пуста · /add для подключения"
    for name, status in board.roster().items():
        spec = agents[name]
        role = f"{spec['source']} · {spec['model'] or 'по умолчанию'} · {spec['role']}"
        yield f"{'◆' if name == board.lead else '·'} {name:<13} {status:<9} {role}"


def job_lines(board, job=None):
    jobs = [board.job(job)] if job else board.rows("SELECT * FROM my_jobs ORDER BY id DESC LIMIT 50")
    if not jobs:
        yield "Заданий пока нет."
    for j in jobs:
        title = j["title"] if job else clip(j["title"], 78)
        yield f"#{j['id']}  {STATES[j['state']]}  ·  {title}"
        if job or j["state"] in ("running", "queued", "stopping"):
            for s in board.rows("SELECT * FROM steps WHERE job=? ORDER BY stage,id", j["id"]):
                yield f"   {s['stage']} · {s['agent']}  {PHASES[s['phase']]}  {STATES[s['state']]}  {s['task'] if job else clip(s['task'], 48)}"
                if job and s["phase"] == "work":
                    yield "       пути: " + s["files"]


def number(arg):
    arg = arg.removeprefix("#")
    if not arg.isdecimal() or not 0 < int(arg) < 2**63:
        raise ValueError("Укажи номер задания, например 1")
    return int(arg)


def command(board, cmd, arg=""):
    arg = arg.strip()
    name = arg.lstrip("@")
    if cmd == "send":
        if arg.startswith("@"):
            parts = arg.split(maxsplit=1)
            if len(parts) != 2:
                raise ValueError("Формат: @имя задание")
            job = board.submit(parts[1], parts[0][1:])
        else:
            job = board.submit(arg)
        return f"#{job} в очереди" + (" · пауза, продолжить: /resume" if board.paused else "")
    if cmd in ("cancel", "retry", "accept", "note"):
        n, _, text = arg.partition(" ")
        board.change(
            cmd,
            number(n),
            text.strip().removeprefix("@") if cmd in ("retry", "accept") else text.strip(),
        )
        return (
            "Уточнение сохранено · текущий шаг увидит его только через inbox"
            if cmd == "note"
            else "Принято"
        )
    if cmd in (
        "context",
        "on",
        "off",
        "lead",
        "role",
        "remove",
        "clear",
        "save",
        "load",
        "add",
        "model",
        "clone",
    ):
        return board.edit_team(cmd, arg)
    if cmd == "sources":
        return "\n".join(
            f"{k:<15} {v.get('title', k)} · {'установлен' if shutil.which(v['cmd'][0]) else 'нет CLI'}"
            for k, v in board.cfg["agents"].items()
        )
    if cmd == "login":
        return login(board, name)
    if cmd == "models":
        source = board.members.get(name, {}).get("source", name)
        if source not in board.cfg["agents"]:
            raise ValueError("Укажи подключение · /sources")
        return (
            "\n".join(catalog(source, board.cfg["agents"][source], board.project))
            or "Автосписок недоступен · введи ID вручную"
        )
    if cmd == "new":
        board.start(arg)
        return f"Новая сессия №{board.sid}"
    if cmd == "switch":
        board.switch(number(arg))
        return f"Сессия №{board.sid}"
    if cmd == "sessions":
        return "\n".join(
            f"{'◆' if board.sid == r['id'] else '·'} {r['id']}  {r['title']}  {r['lead']}"
            for r in board.rows("SELECT * FROM sessions ORDER BY id DESC")
        )
    if cmd == "presets":
        return (
            "\n".join(
                f"{r['name']}  ·  {r['lead']}" for r in board.rows("SELECT * FROM presets ORDER BY name")
            )
            or "Нет сохранённых команд · /save имя"
        )
    if cmd in ("pause", "resume"):
        with board.tx():
            board.set("paused", "1" if cmd == "pause" else "0")
            msg = "Пауза после текущих шагов" if cmd == "pause" else "Очередь включена"
            board.emit(None, "alet", msg)
        if cmd == "resume":
            board.wake()
        return msg
    if cmd == "team":
        return "\n".join(team_lines(board))
    if cmd == "jobs":
        return "\n".join(job_lines(board))
    if cmd == "show":
        return "\n".join(job_lines(board, number(arg)))
    if cmd == "log":
        events = board.events(number(arg) if arg else None, 1000)
        return (
            "\n".join(f"{stamp(e['ts'])}  #{e['job'] or '-'}  {e['who']}  {e['body']}" for e in events)
            or "Лента пуста"
        )
    if cmd == "config":
        return f"Проект: {board.project}\nПрофили: {CONFIG}\nДанные: {board.dir}"
    if cmd in ("say", "inbox"):
        job = number(os.environ.get("ALET_JOB", ""))
        who = os.environ.get("ALET_AGENT")
        if not board.one("SELECT 1 FROM steps WHERE job=? AND agent=? AND state='running'", job, who):
            raise ValueError("Команда доступна агенту во время шага")
        if cmd == "say":
            if not arg:
                raise ValueError("Нужен текст")
            board.emit(job, who, arg[:4000], "chat")
            return "Сообщение опубликовано"
        return (
            "\n".join(
                f"{e['who']}: {e['body']}"
                for e in board.events(job, 500)
                if e["kind"] in ("chat", "note", "result")
            )
            or "Нет сообщений"
        )
    if cmd == "help":
        return HELP
    raise ValueError("Нет такой команды. Справка: /help")
