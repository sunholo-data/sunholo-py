#   Copyright [2024] [Holosun ApS]
#
#   Licensed under the Apache License, Version 2.0 (the "License");
#   you may not use this file except in compliance with the License.
#   You may obtain a copy of the License at
#
#       http://www.apache.org/licenses/LICENSE-2.0
"""Regression tests for the security fixes in 0.146.2."""
import hashlib
import hmac
import io
import os
from types import SimpleNamespace
from unittest import mock

import pytest

from sunholo.agents.special_commands import safe_upload_filename
from sunholo.tools.web_browser import (
    ALLOWED_ELEMENT_OPERATIONS,
    ALLOWED_LOCATOR_METHODS,
    parse_literal_call,
)


def make_flask(interpreter, **kwargs):
    flask = pytest.importorskip("flask")
    from sunholo.agents.flask.vac_routes import VACRoutes

    app = flask.Flask("test")
    VACRoutes(app, interpreter, add_langfuse_eval=False, **kwargs)
    return app


def make_fastapi(interpreter, **kwargs):
    fastapi = pytest.importorskip("fastapi")
    from sunholo.agents.fastapi import vac_routes

    app = fastapi.FastAPI()
    with mock.patch.object(vac_routes, "VACMCPServer", None):
        vac_routes.VACRoutesFastAPI(app, interpreter, add_langfuse_eval=False, **kwargs)
    return app


def answer(*args, **kwargs):
    return {"answer": "ok"}


def fail(*args, **kwargs):
    raise RuntimeError("boom")


@pytest.mark.parametrize("make", [make_flask, make_fastapi])
def test_a2a_is_removed(make):
    with pytest.raises(ValueError, match="A2A support was removed"):
        make(answer, enable_a2a_agent=True)
    app = make(answer, enable_a2a_agent=False)
    rules = [r.rule for r in app.url_map.iter_rules()] if hasattr(app, "url_map") else [r.path for r in app.routes]
    assert "/health" in rules
    assert not [r for r in rules if "a2a" in r or "agent.json" in r]


@pytest.mark.parametrize("raw,expected", [
    ("report.pdf", "report.pdf"),
    ("../../app.py", "app.py"),
    ("/etc/passwd", "passwd"),
    ("..\\..\\app.py", "app.py"),
])
def test_safe_upload_filename(raw, expected):
    assert safe_upload_filename(raw) == expected


@pytest.mark.parametrize("raw", ["", None, "..", "a/..", "dir/", "a\x00b"])
def test_safe_upload_filename_rejects(raw):
    with pytest.raises(ValueError):
        safe_upload_filename(raw)


@pytest.mark.parametrize("upload_works", [True, False])
def test_flask_upload_cannot_escape(tmp_path, monkeypatch, upload_works):
    app = make_flask(answer)
    from sunholo.agents.flask import vac_routes

    cwd = tmp_path / "cwd"
    cwd.mkdir()
    victim = tmp_path / "victim.txt"
    victim.write_text("original")
    monkeypatch.chdir(cwd)
    seen = []

    def upload(path, vector_name):
        with open(path, "rb") as f:
            seen.append((path, f.read()))
        if not upload_works:
            raise RuntimeError("gcs down")
        return "gs://bucket/file"

    monkeypatch.setattr(vac_routes, "add_file_to_gcs", upload)
    app.test_client().post(
        "/vac/demo",
        data={"user_input": "hi", "file": (io.BytesIO(b"ATTACKER"), "../victim.txt")},
        content_type="multipart/form-data",
    )
    assert seen[0][1] == b"ATTACKER"  # the upload itself still works
    assert not os.path.exists(seen[0][0])  # and is cleaned up either way
    assert victim.read_text() == "original"
    assert list(cwd.iterdir()) == []


def test_flask_errors_hide_traceback():
    body = make_flask(answer, vac_interpreter=fail).test_client().post("/vac/demo", json={"user_input": "hi"}).get_data(as_text=True)
    assert "boom" in body
    assert "Traceback" not in body


def test_fastapi_errors_hide_traceback():
    app = make_fastapi(answer, vac_interpreter=fail)
    from fastapi.testclient import TestClient

    body = TestClient(app).post("/vac/demo", json={"user_input": "hi"}).text
    assert "QNA_ERROR" in body
    assert "Traceback" not in body


def test_parse_literal_call_accepts_normal_commands():
    assert parse_literal_call("get_by_role('button', name='Go (now)')", ALLOWED_LOCATOR_METHODS) == (
        "get_by_role", ["button"], {"name": "Go (now)"})
    assert parse_literal_call("click()", ALLOWED_ELEMENT_OPERATIONS) == ("click", [], {})


@pytest.mark.parametrize("expression", [
    "click(__import__('os').system('id'))",
    "click(); import os",
    "evaluate('fetch(1)')",
    "page.evaluate('1')",
    "fill(**{'value': 'x'})",
    "__class__",
])
def test_parse_literal_call_rejects_code(expression):
    with pytest.raises(ValueError):
        parse_literal_call(expression, ALLOWED_ELEMENT_OPERATIONS)


@pytest.mark.asyncio
async def test_email_webhook_requires_valid_signature():
    from sunholo.channels.email import EmailChannel

    channel = EmailChannel()
    channel.webhook_secret = "s3cret"

    def request(headers):
        async def body():
            return b"payload"
        return SimpleNamespace(headers=headers, body=body)

    good = hmac.new(b"s3cret", b"payload", hashlib.sha256).hexdigest()
    assert await channel.validate_webhook(request({"X-Webhook-Signature": good}))
    assert not await channel.validate_webhook(request({"X-Webhook-Signature": "bad"}))
    assert not await channel.validate_webhook(request({}))
    assert not await channel.validate_webhook({})


def test_api_key_validation_is_not_cached_forever():
    from sunholo.agents import swagger

    client = mock.MagicMock()
    client.check.side_effect = [SimpleNamespace(check_errors=[]), SimpleNamespace(check_errors=["revoked"])]
    with mock.patch.object(swagger, "servicecontrol_v1", mock.MagicMock(ServiceControllerClient=lambda: client), create=True), \
         mock.patch.object(swagger, "Timestamp", mock.MagicMock(), create=True):
        assert swagger.validate_api_key("key", "service") is True
        assert swagger.validate_api_key("key", "service") is False
