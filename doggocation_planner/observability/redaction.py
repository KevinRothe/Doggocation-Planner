"""PII redaction for logs, model requests, and background memory writes."""

from __future__ import annotations

import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

_EMAIL_RE = re.compile(
    r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"
)
_PHONE_RE = re.compile(
    r"(?<!\w)(?:\+|00)?\d[\d\s().-]{7,16}\d(?!\w)"
)
_CARD_OR_IBAN_RE = re.compile(
    r"\b(?:[A-Z]{2}\d{2}[A-Z0-9]{10,30}|(?:\d{4}[-\s]?){3}\d{4})\b"
)


def redact_text_pattern(text: str) -> str:
    """Mask email addresses, phone numbers, and card/IBAN strings using regex."""
    if not text:
        return text
    masked = _EMAIL_RE.sub("[REDACTED_EMAIL]", text)
    masked = _CARD_OR_IBAN_RE.sub("[REDACTED_ACCOUNT]", masked)
    masked = _PHONE_RE.sub(_replace_phone_if_likely, masked)
    return masked


def _replace_phone_if_likely(match: re.Match[str]) -> str:
    token = match.group(0)
    digits = [c for c in token if c.isdigit()]
    # Avoid masking short numeric strings or ISO dates like 2027-08-07
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", token):
        return token
    if len(digits) < 8:
        return token
    return "[REDACTED_PHONE]"


def redact_text(
    text: str,
    masking_mode: str = "pattern",
    project_id: str = "",
) -> str:
    """Redact PII using pattern rules locally or Google Cloud DLP when configured."""
    if not text:
        return text
    if masking_mode == "cloud" and project_id:
        try:
            from google.cloud import dlp_v2  # type: ignore

            client = dlp_v2.DlpServiceClient()
            parent = f"projects/{project_id}/locations/global"
            inspect_config = {
                "info_types": [
                    {"name": "EMAIL_ADDRESS"},
                    {"name": "PHONE_NUMBER"},
                    {"name": "IBAN_CODE"},
                    {"name": "CREDIT_CARD_NUMBER"},
                ]
            }
            deidentify_config = {
                "info_type_transformations": {
                    "transformations": [
                        {"primitive_transformation": {"replace_with_info_type_config": {}}}
                    ]
                }
            }
            resp = client.deidentify_content(
                request={
                    "parent": parent,
                    "inspect_config": inspect_config,
                    "deidentify_config": deidentify_config,
                    "item": {"value": text},
                }
            )
            return str(resp.item.value)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "Cloud DLP redaction unavailable; using pattern redaction fallback",
                extra={"error": str(exc)},
            )
    return redact_text_pattern(text)


def redact_structure(
    value: Any,
    masking_mode: str = "pattern",
    project_id: str = "",
) -> Any:
    """Recursively mask PII across strings, lists, and dictionaries."""
    if isinstance(value, str):
        return redact_text(value, masking_mode=masking_mode, project_id=project_id)
    if isinstance(value, list):
        return [redact_structure(item, masking_mode=masking_mode, project_id=project_id) for item in value]
    if isinstance(value, dict):
        return {
            k: redact_structure(v, masking_mode=masking_mode, project_id=project_id)
            for k, v in value.items()
        }
    return value
