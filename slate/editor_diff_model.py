"""Pure diff projections; historical rows never belong to editable source."""

from dataclasses import dataclass
from difflib import SequenceMatcher


@dataclass(frozen=True)
class DiffRow:
    """Describe a visual line and its optional current-document coordinates."""

    text: str
    kind: str
    old_line: int | None
    new_line: int | None
    gap_start: int | None = None
    gap_end: int | None = None


def project_diff(before: str, current: str, *, ignore_whitespace: bool = False) -> list[DiffRow]:
    """Build a unified projection without adding diff markers to source text."""

    # 2026-10-30: separate presentation from canonical text so deleted rows
    # cannot leak into saves or create a second editable document.
    old = before.splitlines(keepends=True)
    new = current.splitlines(keepends=True)
    # 2026-11-11: come Ignore whitespaces di PhpStorm, confrontare il contenuto
    # non whitespace di ciascuna riga, senza ignorare righe aggiunte o spezzate.
    # Le chiavi normalizzate non devono mai sostituire il testo delle proiezioni.
    old_keys = ["".join(line.split()) for line in old] if ignore_whitespace else old
    new_keys = ["".join(line.split()) for line in new] if ignore_whitespace else new
    # 2026-11-13: autojunk scarta righe frequenti (blank, liste e delimitatori
    # Markdown) oltre 200 righe, trasformando edit locali in sostituzioni estese.
    # Conservare questi punti di allineamento e sottrarre prima prefisso/suffisso
    # comuni evita anche lavoro quadratico sui lunghi tratti ripetitivi invariati.
    prefix = 0
    common = min(len(old_keys), len(new_keys))
    while prefix < common and old_keys[prefix] == new_keys[prefix]:
        prefix += 1
    suffix = 0
    while (suffix < common - prefix
           and old_keys[len(old_keys) - suffix - 1] == new_keys[len(new_keys) - suffix - 1]):
        suffix += 1
    old_end = len(old_keys) - suffix
    new_end = len(new_keys) - suffix
    operations = []
    if prefix:
        operations.append(("equal", 0, prefix, 0, prefix))
    for operation, start_old, end_old, start_new, end_new in SequenceMatcher(
        None, old_keys[prefix:old_end], new_keys[prefix:new_end], autojunk=False
    ).get_opcodes():
        operations.append((operation, start_old + prefix, end_old + prefix,
                           start_new + prefix, end_new + prefix))
    if suffix:
        operations.append(("equal", old_end, len(old_keys), new_end, len(new_keys)))
    rows = []
    for operation, start_old, end_old, start_new, end_new in operations:
        if operation == "equal":
            for offset in range(end_new - start_new):
                rows.append(DiffRow(new[start_new + offset], "equal",
                                    start_old + offset, start_new + offset))
            continue
        # Replacements retain old rows as read-only history before new rows.
        for index in range(start_old, end_old):
            rows.append(DiffRow(old[index], "removed", index, None))
        for index in range(start_new, end_new):
            rows.append(DiffRow(new[index], "added", None, index))
    return rows


def compact_rows(rows: list[DiffRow], context: int = 3,
                 expanded: set[tuple[int, int]] | None = None) -> list[DiffRow]:
    """Keep changed blocks with context and represent omitted ranges explicitly."""

    # 2026-10-30: compact mode is only a projection; hidden equal lines remain
    # in the canonical source and cannot be deleted by a visible selection.
    expanded = expanded or set()
    output = []
    index = 0
    while index < len(rows):
        if rows[index].kind != "equal":
            output.append(rows[index])
            index += 1
            continue
        end = index
        while end < len(rows) and rows[end].kind == "equal":
            end += 1
        head = min(end, index + context) if index else index
        tail = max(head, end - context) if end < len(rows) else end
        if (head, tail) in expanded or head == tail:
            output.extend(rows[index:end])
        else:
            output.extend(rows[index:head])
            output.append(DiffRow(f"⋯ {tail - head} unchanged lines · double-click to expand ⋯\n",
                                  "omitted", None, None, head, tail))
            output.extend(rows[tail:end])
        index = end
    return output
