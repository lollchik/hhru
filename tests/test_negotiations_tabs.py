from hhru_bot.negotiations_tabs import HEADING, TABS, parse_tabs


def test_counts():
    rows = ["Все 2\u202f345", "Приглашение 0", *TABS[2:]]
    result = parse_tabs([HEADING], rows)
    assert result["Все"] == 2345
    assert result["Приглашение"] == 0
    assert result["Архив"] is None


def test_heading():
    for headings in ([], ["Other"], [HEADING, HEADING]):
        assert parse_tabs(headings, TABS) is None


def test_bad_tabs():
    for label in ("Other", "Архив", "Все -2", "Все 1 23", ""):
        assert parse_tabs([HEADING], [label, *TABS[1:]]) is None
    assert parse_tabs([HEADING], TABS[:-1]) is None
