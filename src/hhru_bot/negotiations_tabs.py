"""Parse visible tab labels. Missing counts remain unknown."""

import re

HEADING = "Отклики и приглашения"
TABS = ("Все", "Приглашение", "Собеседование", "Выход на работу",
        "Ожидание", "Отказ", "Удалённые", "Архив")


def parse_tabs(headings, labels):
    """Return counts or None for an incomplete or ambiguous layout."""
    if list(headings) != [HEADING]:
        return None
    counts = {}
    for text in labels:
        if not isinstance(text, str) or len(text) > 80:
            return None
        match = re.fullmatch(
            r"(.+?)(?: (0|[1-9][0-9]*|[1-9][0-9]{0,2}(?: [0-9]{3})+))?",
            " ".join(text.split()),
        )
        if not match:
            return None
        name, value = match.groups()
        if name not in TABS or name in counts:
            return None
        counts[name] = int(value.replace(" ", "")) if value else None
    return counts if len(counts) == len(TABS) else None
