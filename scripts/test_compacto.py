"""Ejecuta las suites de Fincheck con salida compacta y diagnóstico recuperable."""

from __future__ import annotations

import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
FRONTEND_ROOT = REPO_ROOT / "webapp" / "frontend"
VERBOSITY_OPTION = re.compile(r"^-[qv]+$")


def _has_verbosity_option(arguments: list[str]) -> bool:
    return any(
        VERBOSITY_OPTION.fullmatch(argument)
        or argument in {"--quiet", "--verbose"}
        for argument in arguments
    )


def _resolve_npm() -> str:
    candidates = ("npm.cmd", "npm") if os.name == "nt" else ("npm", "npm.cmd")
    for candidate in candidates:
        resolved = shutil.which(candidate)
        if resolved:
            return resolved
    raise FileNotFoundError("No se encontró npm ni npm.cmd en PATH.")


def _backend_python() -> str:
    """Python con pytest: el actual si lo tiene, si no el .venv del repo."""
    if importlib.util.find_spec("pytest") is not None:
        return sys.executable
    venv_python = REPO_ROOT / ".venv" / ("Scripts" if os.name == "nt" else "bin") / (
        "python.exe" if os.name == "nt" else "python"
    )
    return str(venv_python) if venv_python.exists() else sys.executable


def _command_for(suite: str, arguments: list[str]) -> tuple[list[str], Path]:
    if suite == "backend":
        pytest_arguments = list(arguments)
        if not _has_verbosity_option(pytest_arguments):
            pytest_arguments.insert(0, "-q")
        return [_backend_python(), "-m", "pytest", *pytest_arguments], REPO_ROOT

    return [_resolve_npm(), "test", "--", *arguments], FRONTEND_ROOT


def _success_lines(output_path: Path, suite: str) -> tuple[list[str], bool]:
    summary: list[str] = []
    warnings_found = False

    with output_path.open("r", encoding="utf-8", errors="replace") as output:
        for raw_line in output:
            line = raw_line.rstrip("\r\n")
            lowered = line.lower()
            if (
                "warnings summary" in lowered
                or re.search(r"\b\d+ warnings?\b", lowered)
                or re.match(r"^\s*(?:npm\s+warn|warning\b|stderr\s*\|)", lowered)
            ):
                warnings_found = True

            if suite == "backend":
                if re.search(
                    r"\b(?:passed|skipped|xfailed|xpassed)\b.*\bin\s+[\d.]+s\b",
                    line,
                ):
                    summary = [line]
            elif re.match(r"^\s*(?:Test Files|Tests|Duration)\s", line):
                summary.append(line)

    return summary, warnings_found


def _copy_output(output_path: Path) -> None:
    with output_path.open("rb") as source:
        shutil.copyfileobj(source, sys.stdout.buffer)
    sys.stdout.buffer.flush()


def run(suite: str, arguments: list[str]) -> int:
    try:
        command, working_directory = _command_for(suite, arguments)
    except OSError as error:
        print(f"No se pudo preparar el runner: {error}", file=sys.stderr)
        return 127

    descriptor, temporary_name = tempfile.mkstemp(prefix="fincheck-tests-", suffix=".log")
    os.close(descriptor)
    output_path = Path(temporary_name)

    try:
        with output_path.open("wb") as output:
            completed = subprocess.run(
                command,
                cwd=working_directory,
                stdout=output,
                stderr=subprocess.STDOUT,
                check=False,
            )
    except OSError as error:
        print(f"No se pudo iniciar el runner: {error}", file=sys.stderr)
        print(f"Output conservado en: {output_path}", file=sys.stderr)
        return 127

    exit_code = completed.returncode
    if exit_code != 0:
        _copy_output(output_path)
        print(f"Output completo conservado en: {output_path}", file=sys.stderr)
        return exit_code

    summary, warnings_found = _success_lines(output_path, suite)
    if warnings_found:
        _copy_output(output_path)
    elif summary:
        print("\n".join(summary))
    else:
        print("Tests completados correctamente.")

    output_path.unlink()
    return 0


def main(arguments: list[str] | None = None) -> int:
    cli_arguments = list(sys.argv[1:] if arguments is None else arguments)
    if not cli_arguments or cli_arguments[0] not in {"backend", "frontend"}:
        print(
            "Uso: python scripts/test_compacto.py {backend|frontend} [argumentos]",
            file=sys.stderr,
        )
        return 2

    return run(cli_arguments[0], cli_arguments[1:])


if __name__ == "__main__":
    raise SystemExit(main())
