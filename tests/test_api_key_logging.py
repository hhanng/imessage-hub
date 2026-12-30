"""The Gemini API key must never reach a URL: httpx logs URLs and puts them in errors."""

from __future__ import annotations

import logging

import httpx
import pytest

from imessage_hub import cli, llm_extractor
from imessage_hub.config import HubConfig

FAKE_KEY = "fake-key-for-test"


@pytest.mark.parametrize("caller", ["extractor", "cli"])
def test_gemini_key_is_sent_in_header_and_never_logged(caller, monkeypatch, caplog):
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(400, json={"error": {"message": "bad request"}})

    def post(url, **kwargs):
        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            return client.post(url, **kwargs)

    monkeypatch.setattr(httpx, "post", post)
    monkeypatch.setattr(llm_extractor, "load_local_env", lambda *a, **k: None)
    monkeypatch.setenv("GEMINI_API_KEY", FAKE_KEY)
    caplog.set_level(logging.INFO)

    if caller == "extractor":
        with pytest.raises(httpx.HTTPStatusError) as err:
            llm_extractor._call_gemini(HubConfig(), "system", "user")
        assert FAKE_KEY not in str(err.value)
        assert len(seen) == 2  # first try and the retry without thinkingConfig
    else:
        ok, message = cli._verify_gemini_key(FAKE_KEY, "gemini-3.1-flash-lite")
        assert not ok
        assert FAKE_KEY not in message

    assert seen
    for request in seen:
        assert FAKE_KEY not in str(request.url)
        assert request.headers["x-goog-api-key"] == FAKE_KEY
    assert "HTTP Request" in caplog.text
    assert FAKE_KEY not in caplog.text
