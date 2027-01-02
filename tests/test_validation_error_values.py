"""Unit tests for validation error value coercion (no full app fixture)."""

import json

import pytest

from app.core.errors.handlers import _validation_error_value


@pytest.mark.parametrize(
    ("field", "raw", "expected"),
    [
        ("api_key", "secret-key", "[redacted]"),
        ("body.api_key", "secret-key", "[redacted]"),
        ("narrative", "visible text", "visible text"),
        ("", b"raw request body", None),
        ("count", float("nan"), None),
    ],
)
def test_validation_error_value(field, raw, expected):
    assert _validation_error_value(field, raw) == expected
    # Handler output must always be JSON-serializable.
    json.dumps({"value": _validation_error_value(field, raw)})