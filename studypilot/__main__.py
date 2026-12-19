"""Command line: python -m studypilot <command>."""

import argparse
import logging
import shutil
import subprocess
import sys

from studypilot import db
from studypilot.config import settings


def _print_checks(checks) -> int:
    """Print (name, passed, detail) checks as PASS or FAIL; return the exit code."""
    failed = False
    for name, passed, detail in checks:
        failed |= not passed
        print(f"{'PASS' if passed else 'FAIL'}  {name}: {detail}")
    return int(failed)


def smoke(_: argparse.Namespace) -> int:
    """Check the key, chat, tool calling and embeddings on Lehmus (VPN)."""
    from studypilot.llm import smoke_checks

    return _print_checks(smoke_checks())


def sync(_: argparse.Namespace) -> int:
    """Index new or changed files in lecture_materials/ (VPN)."""
    from studypilot.llm import LLMError
    from studypilot.rag.sync import sync as run_sync

    try:
        report = run_sync()
    except LLMError as error:
        print(f"Sync stopped: {error}")
        return 1
    print(report.message)
    for topic in report.topics:
        print(f"  - {topic}")
    return int(bool(report.failed_checks))


def rag_check(_: argparse.Namespace) -> int:
    """Check the health of the course index (VPN)."""
    from studypilot.rag.check import run_checks

    return _print_checks(run_checks())


def web(_: argparse.Namespace) -> int:
    """Start adk web with the SQLite session store (VPN)."""
    from studypilot.llm import LLMError, require_key

    try:
        require_key()
    except LLMError as error:
        print(error)
        return 1
    settings.ensure_dirs()
    sessions = f"sqlite:///{settings.SESSIONS_DB.as_posix()}"
    command = [sys.executable, "-m", "google.adk.cli", "web", "agents", "--no-reload", "--session_service_uri", sessions]
    try:
        return subprocess.run(command, cwd=settings.ROOT).returncode
    except KeyboardInterrupt:
        return 0


def clear_progress() -> None:
    """Delete all answers, quizzes and plans; keep the index and topics."""
    with db.connect() as connection:
        for table in ("answers", "quizzes", "plans"):
            connection.execute(f"DELETE FROM {table}")
    shutil.rmtree(settings.QUIZ_DIR, ignore_errors=True)
    settings.ensure_dirs()


def reset(args: argparse.Namespace) -> int:
    """Delete all progress, quizzes and plans, after a confirmation."""
    extra = ", the index, topics and chat sessions" if args.all else ""
    if input(f"Type RESET to delete all progress, quizzes and plans{extra}: ") != "RESET":
        print("Nothing was deleted.")
        return 1
    try:
        clear_progress()
        if args.all:
            settings.DB_PATH.unlink(missing_ok=True)
            settings.SESSIONS_DB.unlink(missing_ok=True)
            shutil.rmtree(settings.CHROMA_DIR)
    except PermissionError:
        print("Some files are in use. Stop `python -m studypilot web` and try again.")
        return 1
    print("Done.")
    return 0


COMMANDS = {"smoke": smoke, "sync": sync, "rag-check": rag_check, "web": web, "reset": reset}


def main(argv: list[str] | None = None) -> int:
    """Run one command and return its exit code."""
    parser = argparse.ArgumentParser(prog="python -m studypilot")
    commands = parser.add_subparsers(dest="command", required=True)
    for name, function in COMMANDS.items():
        command = commands.add_parser(name, help=function.__doc__)
        if function is reset:
            command.add_argument("--all", action="store_true", help="also delete the index, topics and chat sessions")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")  # old Windows consoles lack some symbols
    logging.basicConfig(level=settings.LOG_LEVEL, format="%(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("LiteLLM").setLevel(logging.WARNING)
    return COMMANDS[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
