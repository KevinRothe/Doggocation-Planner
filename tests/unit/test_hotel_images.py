"""Unit tests for SSRF-safe hotel OpenGraph image extraction."""

from __future__ import annotations

from doggocation_planner.services.hotel_images import (
    extract_og_image_url,
    is_safe_public_https_url,
)


def test_extract_og_image_prefers_og_and_resolves_relative() -> None:
    html_doc = """
    <html><head>
      <meta name="twitter:image" content="/images/twitter.jpg" />
      <meta property="og:image" content="/photos/hotel-front.jpg" />
    </head></html>
    """
    assert (
        extract_og_image_url(html_doc, "https://hotel-example.eu/rooms")
        == "https://hotel-example.eu/photos/hotel-front.jpg"
    )


def test_extract_og_image_skips_favicon_and_non_https() -> None:
    html_doc = """
    <html><head>
      <meta property="og:image" content="https://hotel-example.eu/favicon.ico" />
      <meta name="twitter:image" content="http://insecure.example/pic.jpg" />
    </head></html>
    """
    assert extract_og_image_url(html_doc, "https://hotel-example.eu/") is None


def test_ssrf_guard_rejects_local_and_private_urls() -> None:
    assert not is_safe_public_https_url("http://example.com/")
    assert not is_safe_public_https_url("https://localhost/admin")
    assert not is_safe_public_https_url("https://127.0.0.1/secret")
    assert not is_safe_public_https_url("https://169.254.169.254/latest/meta-data")
    assert not is_safe_public_https_url("https://10.0.0.1/internal")
