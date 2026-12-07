from __future__ import annotations

import re
from datetime import date

DATE = re.compile(r"(?P<year>\d{4})(?:/(?P<semester>[12])|-(?P<month>\d{2})(?:-(?P<day>\d{2}))?)?")
DATE_FORMS = "a year (2026), a semester (2026/1), a month (2026-03) or a day (2026-03-15)"
MONTHS = {
    "pt-BR": ("janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro", "novembro", "dezembro"),
    "en": ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"),
}


def parse_date(text: str) -> re.Match[str]:
    match = DATE.fullmatch(text) if isinstance(text, str) else None
    if match is None:
        raise ValueError(f"Dates are {DATE_FORMS}")
    year = int(match["year"])
    if year < 1:
        raise ValueError(f"Invalid year in {text}")
    if match["day"]:
        date(year, int(match["month"]), int(match["day"]))
    elif match["month"] and not 1 <= int(match["month"]) <= 12:
        raise ValueError(f"Invalid month in {text}")
    return match


def check_date(text: str) -> str:
    parse_date(text)
    return text


def optional_date(value: str | None) -> str | None:
    return check_date(value) if value else None


def format_date(text: str, language: str) -> str:
    match = parse_date(text)
    if match["semester"] or not match["month"]:
        return text
    month = MONTHS[language][int(match["month"]) - 1]
    if not match["day"]:
        return f"{month} de {match['year']}" if language == "pt-BR" else f"{month} {match['year']}"
    day = int(match["day"])
    return f"{day} de {month} de {match['year']}" if language == "pt-BR" else f"{month} {day}, {match['year']}"
