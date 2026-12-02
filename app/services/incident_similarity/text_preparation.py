
"""Prepare incident data as text for semantic embedding."""

from datetime import date
from typing import Any


def prepare_incident_text(
    incident: Any,
    incident_contract: dict | None = None,
    transcript: str | None = None,
) -> str:
    """Convert incident information into a consistent text representation."""

    sections: list[str] = []

    def add_section(label: str, value: Any) -> None:
        if value is None:
            return

        if isinstance(value, str):
            cleaned = value.strip()
            if cleaned:
                sections.append(f"{label}: {cleaned}")

        elif isinstance(value, (list, tuple)):
            cleaned_items = [
                str(item).strip()
                for item in value
                if item is not None and str(item).strip()
            ]
            if cleaned_items:
                sections.append(f"{label}: {', '.join(cleaned_items)}")

        elif isinstance(value, (int, float, date)):
            sections.append(f"{label}: {value}")

    add_section("Incident name", getattr(incident, "incident_name", None))
    add_section("Incident type", getattr(incident, "incident_type", None))
    add_section("Incident date", getattr(incident, "incident_date", None))
    add_section("Tags", getattr(incident, "tags", None))
    add_section("Notes", getattr(incident, "notes", None))

    if incident_contract:
        allowed_fields = (
            "description",
            "incident_description",
            "location",
            "cause",
            "consequences",
            "actions_taken",
        )

        for field in allowed_fields:
            add_section(
                field.replace("_", " ").title(),
                incident_contract.get(field),
            )

    if not sections and transcript:
        add_section("Incident transcript", transcript)

    return "\n".join(sections)
