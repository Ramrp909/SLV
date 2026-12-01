"""Pure adjustment rule helpers.

No Django imports, no database access - safe to unit test in isolation.
"""


def build_adjustment_reason(reason_code: str, note: str = "") -> str:
    """Build the movement reason text from a reason code and an optional note.

    ``CODE`` with no note stays ``CODE``; with a note it becomes
    ``CODE: note`` with the note stripped of surrounding whitespace.
    """
    note = (note or "").strip()
    return reason_code if not note else f"{reason_code}: {note}"
