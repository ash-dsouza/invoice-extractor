"""Decide: straight through, or a human looks first."""
from __future__ import annotations

from dataclasses import dataclass

from .config import Settings
from .schema import STRICT_FIELDS, Flag, Issue, RawInvoice, Status


@dataclass
class Decision:
    status: Status
    flags: list[Flag]


def route(raw: RawInvoice, issues: list[Issue], settings: Settings) -> Decision:
    """Any validation issue (error *or* warning) or any low-confidence field sends the
    invoice to review. Conservative by design: a false review costs a minute, a false
    auto-approval costs a wrong payment."""
    flags = [Flag(field=i.field, kind="validation", message=i.message) for i in issues]

    for path, f in raw.iter_fields():
        if f.value is None or not f.value.strip():
            continue  # absent fields are handled by validation ("missing")
        base = path.rsplit(".", 1)[-1]
        threshold = (
            settings.strict_confidence_threshold
            if base in STRICT_FIELDS
            else settings.confidence_threshold
        )
        if f.confidence < threshold:
            flags.append(
                Flag(
                    field=path,
                    kind="low_confidence",
                    message=f"Model confidence {f.confidence:.0%} is below {threshold:.0%}",
                    confidence=f.confidence,
                )
            )
    return Decision(Status.NEEDS_REVIEW if flags else Status.AUTO_APPROVED, flags)
