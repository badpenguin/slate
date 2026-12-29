"""Recognize explicit terminal file references while confining them to a project."""

from pathlib import Path
import re


# 2026-11-23: richiedere un percorso o un nome con punto limita i falsi link
# come orari e rapporti numerici. Il matcher VTE offre soltanto navigazione
# esplicita: nessun testo del terminale viene usato come stato applicativo.
TERMINAL_FILE_PATTERN = (
    r"(?<![\w/.:@+~-])(?P<path>/?(?:[\w.@+~-]+/)+[\w.@+~-]+|[\w@+~-]*\.[\w.@+~-]+)"
    r":(?P<line>[1-9][0-9]{0,8})(?::[1-9][0-9]{0,8})?(?![\w:])"
)


def resolve_terminal_reference(root: str, text: str) -> tuple[str, str, int] | None:
    """Return canonical root, relative file and line only for an existing in-project file."""

    match = re.fullmatch(TERMINAL_FILE_PATTERN, text)
    if match is None:
        return None
    path = Path(match.group("path"))
    if ".." in path.parts:
        return None
    try:
        project_root = Path(root).resolve(strict=True)
        target = (project_root / path).resolve(strict=True)
        relative = target.relative_to(project_root)
        if not target.is_file():
            return None
    except (OSError, RuntimeError, ValueError):
        return None
    return str(project_root), relative.as_posix(), int(match.group("line"))
