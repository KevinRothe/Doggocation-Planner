"""Structured JSON logging with mandatory PII redaction filter."""

from __future__ import annotations

import json
import logging
import sys
from datetime import UTC, datetime
from typing import Any

from doggocation_planner.observability.redaction import redact_structure, redact_text

_RESERVED_EXTRA_KEYS = (
    "session_id",
    "user_id",
    "call_id",
    "tool_name",
    "status",
    "latency_ms",
    "event",
    "tool_args",
    "result_summary",
    "error",
)


class PIIRedactionFilter(logging.Filter):
    """Scrubs email addresses, phone numbers, and card/IBAN strings from log records."""

    def __init__(self, masking_mode: str = "pattern", project_id: str = "") -> None:
        super().__init__()
        self.masking_mode = masking_mode
        self.project_id = project_id

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            rendered = record.getMessage()
            record.msg = redact_text(
                rendered,
                masking_mode=self.masking_mode,
                project_id=self.project_id,
            )
            record.args = ()
            for key in _RESERVED_EXTRA_KEYS:
                if hasattr(record, key):
                    val = getattr(record, key)
                    setattr(
                        record,
                        key,
                        redact_structure(
                            val,
                            masking_mode=self.masking_mode,
                            project_id=self.project_id,
                        ),
                    )
        except (TypeError, ValueError):
            record.args = record.args
        return True


class JsonLogFormatter(logging.Formatter):
    """Formats every log record as a single compact JSON object."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key in _RESERVED_EXTRA_KEYS:
            if hasattr(record, key):
                val = getattr(record, key)
                if val is not None:
                    payload[key] = val
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


def configure_logging(
    level: str = "INFO",
    masking_mode: str = "pattern",
    project_id: str = "",
) -> logging.Logger:
    """Configure root structured JSON logging with PII redaction."""
    root = logging.getLogger()
    numeric_level = getattr(logging, level.upper(), logging.INFO)
    root.setLevel(numeric_level)

    # Replace non-JSON handlers while avoiding duplicates on repeated calls
    for handler in list(root.handlers):
        root.removeHandler(handler)

    stream_handler = logging.StreamHandler(sys.stdout)
    stream_handler.setLevel(numeric_level)
    stream_handler.addFilter(PIIRedactionFilter(masking_mode=masking_mode, project_id=project_id))
    stream_handler.setFormatter(JsonLogFormatter())
    root.addHandler(stream_handler)
    return root
