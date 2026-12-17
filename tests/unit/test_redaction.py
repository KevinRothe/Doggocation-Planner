"""Tests for regex and structure PII redaction."""

from __future__ import annotations

from doggocation_planner.observability.redaction import redact_structure, redact_text


def test_redact_text_masks_emails_and_phones_preserves_iso_dates() -> None:
    raw = (
        "Email me at anna.mueller@example.de or call +49 89 1234-5678 "
        "(or 0171 9876543) about trip 2027-08-07 to 2027-08-14."
    )
    masked = redact_text(raw)
    assert "anna.mueller@example.de" not in masked
    assert "1234-5678" not in masked
    assert "9876543" not in masked
    assert "[REDACTED_EMAIL]" in masked
    assert "[REDACTED_PHONE]" in masked
    assert "2027-08-07" in masked
    assert "2027-08-14" in masked


def test_redact_structure_recurses_dicts_and_lists() -> None:
    payload = {
        "user": "contact@domain.org",
        "notes": ["Call +43 1 55566677", "2 nights"],
        "count": 2,
    }
    clean = redact_structure(payload)
    assert clean["user"] == "[REDACTED_EMAIL]"
    assert clean["notes"][0] == "Call [REDACTED_PHONE]"
    assert clean["notes"][1] == "2 nights"
    assert clean["count"] == 2


def test_redact_text_cloud_dlp_and_fallback(monkeypatch) -> None:
    import sys
    import types

    class _FakeItem:
        value = "Contact [EMAIL_ADDRESS]"

    class _FakeResp:
        item = _FakeItem()

    class _FakeDlpClient:
        def deidentify_content(self, request: dict) -> _FakeResp:
            assert "projects/demo-proj/locations/global" == request["parent"]
            return _FakeResp()

    fake_dlp_mod = types.SimpleNamespace(DlpServiceClient=_FakeDlpClient)
    fake_cloud_pkg = types.SimpleNamespace(dlp_v2=fake_dlp_mod)
    monkeypatch.setitem(sys.modules, "google.cloud", fake_cloud_pkg)
    monkeypatch.setitem(sys.modules, "google.cloud.dlp_v2", fake_dlp_mod)

    out = redact_text("Contact a@b.com", masking_mode="cloud", project_id="demo-proj")
    assert out == "Contact [EMAIL_ADDRESS]"

    class _BrokenDlpClient:
        def deidentify_content(self, request: dict) -> None:
            raise RuntimeError("DLP offline")

    fake_dlp_mod.DlpServiceClient = _BrokenDlpClient
    fallback = redact_text("Contact a@b.com", masking_mode="cloud", project_id="demo-proj")
    assert fallback == "Contact [REDACTED_EMAIL]"
