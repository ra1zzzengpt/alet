import argparse
import os
import sqlite3
import sys

from app.control import command
from app.store import Board


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(
        prog="alet",
        description="alet · multi-agent terminal",
        epilog='Run without a command to open the console. Examples: alet team · alet send "task" · alet help',
    )
    parser.add_argument(
        "-c", "--continue", dest="resume", action="store_true", help="continue the last session"
    )
    parser.add_argument("-s", "--session", type=int, help="open a session by number")
    parser.add_argument("-C", "--project", help="project directory")
    parser.add_argument(
        "--demo",
        action="store_true",
        default=os.getenv("ALET_DEMO") == "1",
        help="simulate a team without calling any models",
    )
    parser.add_argument(
        "action",
        nargs="?",
        help="add, login, models, model, team, sessions, send, jobs, log, help",
    )
    parser.add_argument("text", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if os.getenv("ALET_AGENT") and args.action not in ("inbox", "say"):
        raise ValueError("Agents can only use inbox and say")
    board = Board(args.project, args.demo)
    if args.session is not None:
        board.switch(args.session)
    if args.action == "_worker":
        from app.worker import worker

        worker(board)
    elif args.action:
        print(command(board, args.action.lstrip("/"), " ".join(args.text)))
    elif sys.stdin.isatty() and sys.stdout.isatty():
        from app.console import run

        if not (args.demo or args.resume or args.session is not None):
            board.start(reuse_empty=True)
        run(board)
    else:
        parser.print_help()


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, sqlite3.Error) as exc:
        sys.exit(f"alet: {exc}")
