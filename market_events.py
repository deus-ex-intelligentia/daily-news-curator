"""Build reminders from published event dates recorded in KST."""

from datetime import date

import yaml


def calendar_reminders(path, today):
    config = yaml.safe_load(path.read_text(encoding="utf-8"))
    events = config.get("events") if isinstance(config, dict) else None
    if not isinstance(events, list):
        raise ValueError("Expected an events list")
    upcoming = set()
    for event in events:
        if not isinstance(event, dict):
            raise ValueError("Expected an event mapping")
        day, name, source = (event.get(key) for key in ("date", "name", "source"))
        if type(day) is not date or not isinstance(name, str) or not name.strip():
            raise ValueError("Expected a KST date and event name")
        if not isinstance(source, str) or not source.startswith("https://"):
            raise ValueError("Expected an HTTPS source link")
        days = (day - today).days
        if 1 <= days <= 3:
            upcoming.add((day, name, source))
    if not upcoming:
        return ""
    lines = ["Market calendar · KST"]
    for day, name, source in sorted(upcoming):
        days = (day - today).days
        lines.append(f"{day:%Y-%m-%d} · {name} · in {days} day{'s' if days != 1 else ''}\n{source}")
    return "\n\n".join(lines)
