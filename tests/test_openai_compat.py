"""Tests for providers/openai_compat.py with MOCKED requests/socket: URL building,
the api_prefix (Gemini's /v1beta/openai), provider_type, the socket-probe port,
request shaping, SSE parsing, error mapping. No network.

Regression: base_url used .rstrip("/v1"), which strips CHARACTERS, so the
default "http://localhost:8081" became "http://localhost:808".
"""
import json
from unittest.mock import MagicMock, patch

import pytest

from erebos.providers.base import (
    ProviderAuthError,
    ProviderModelNotFoundError,
    ProviderRateLimitError,
)
from erebos.providers.openai_compat import OpenAICompatClient

GEMINI = dict(
    base_url="https://generativelanguage.googleapis.com",
    api_prefix="/v1beta/openai",
    api_key="test-key",
    provider_type="cloud",
)


def _resp(status=200, payload=None, headers=None, lines=None):
    r = MagicMock()
    r.status_code = status
    r.headers = headers or {}
    r.json.return_value = payload or {}
    r.raise_for_status.return_value = None
    r.iter_lines.return_value = iter(lines or [])
    r.__enter__ = lambda s: s
    r.__exit__ = lambda s, *a: False
    return r


# --- base_url + api_prefix ---------------------------------------------------

@pytest.mark.parametrize("given, expected", [
    ("http://localhost:8081", "http://localhost:8081"),          # the regression
    ("http://localhost:8081/", "http://localhost:8081"),
    ("http://localhost:8081/v1", "http://localhost:8081"),
    ("http://localhost:8081/v1/", "http://localhost:8081"),
    ("http://100.126.134.91:8081", "http://100.126.134.91:8081"),
    ("http://host:9001", "http://host:9001"),                     # ends in "1" too
])
def test_base_url_keeps_port_and_drops_v1_suffix(given, expected):
    assert OpenAICompatClient(base_url=given).base_url == expected


def test_default_routes_are_v1():
    c = OpenAICompatClient(base_url="http://localhost:8081")
    assert c._api("models") == "http://localhost:8081/v1/models"
    assert c._api("/chat/completions") == "http://localhost:8081/v1/chat/completions"


@pytest.mark.parametrize("prefix", ["/v1beta/openai", "v1beta/openai", "/v1beta/openai/"])
def test_gemini_prefix_any_spelling(prefix):
    c = OpenAICompatClient(**{**GEMINI, "api_prefix": prefix})
    assert c._api("chat/completions") == (
        "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
    )


def test_gemini_full_url_as_base_is_tolerated():
    c = OpenAICompatClient(**{**GEMINI,
                              "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/"})
    assert c.base_url == "https://generativelanguage.googleapis.com"
    assert c._api("models").endswith("/v1beta/openai/models")


def test_empty_prefix():
    c = OpenAICompatClient(base_url="http://h:1234", api_prefix="")
    assert c._api("models") == "http://h:1234/models"


# --- provider_type -----------------------------------------------------------

@pytest.mark.parametrize("url, kind", [
    ("http://localhost:8081", "local"),
    ("http://127.0.0.1:8081", "local"),
    ("http://[::1]:8081", "local"),
    ("http://100.126.134.91:8081", "network"),
    ("https://generativelanguage.googleapis.com", "network"),  # never inferred as cloud
])
def test_provider_type_inferred(url, kind):
    assert OpenAICompatClient(base_url=url).provider_type == kind


def test_provider_type_explicit_cloud():
    assert OpenAICompatClient(**GEMINI).provider_type == "cloud"


def test_provider_type_invalid_rejected():
    with pytest.raises(ValueError):
        OpenAICompatClient(base_url="http://h:1", provider_type="remote")


# --- socket probe target -----------------------------------------------------

@pytest.mark.parametrize("url, expected", [
    ("http://localhost:8081", ("localhost", 8081)),
    ("http://h", ("h", OpenAICompatClient.DEFAULT_PORT)),        # historical default
    ("https://generativelanguage.googleapis.com", ("generativelanguage.googleapis.com", 443)),
    ("https://h:8443", ("h", 8443)),
])
def test_host_port(url, expected):
    assert OpenAICompatClient(base_url=url)._host_port() == expected


# --- requests ------------------------------------------------------------------

@patch("erebos.providers.openai_compat.requests.post")
def test_chat_gemini_request_shape(post):
    post.return_value = _resp(payload={"choices": [{"message": {"content": "pong"}}]})
    c = OpenAICompatClient(**GEMINI)
    out = c._chat("gemini-flash", [{"role": "user", "content": "ping"}])
    assert out == "pong"
    url = post.call_args.args[0]
    kw = post.call_args.kwargs
    assert url == "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
    assert kw["headers"]["Authorization"] == "Bearer test-key"
    assert kw["json"] == {"model": "gemini-flash",
                          "messages": [{"role": "user", "content": "ping"}],
                          "stream": False}


@patch("erebos.providers.openai_compat.requests.post")
def test_stream_parses_sse(post):
    chunk = lambda t: ("data: " + json.dumps({"choices": [{"delta": {"content": t}}]})).encode()
    post.return_value = _resp(lines=[b": keepalive", chunk("po"), b"", chunk("ng"), b"data: [DONE]",
                                     chunk("never")])
    c = OpenAICompatClient(**GEMINI)
    assert "".join(c._stream_chat("gemini-flash", [{"role": "user", "content": "x"}])) == "pong"
    assert post.call_args.kwargs["json"]["stream"] is True


@patch("erebos.providers.openai_compat.requests.get")
def test_list_models(get):
    get.return_value = _resp(payload={"object": "list",
                                      "data": [{"id": "models/gemini-a"}, {"id": "models/gemini-b"}]})
    c = OpenAICompatClient(**GEMINI)
    assert c.list_models() == ["models/gemini-a", "models/gemini-b"]
    assert get.call_args.args[0].endswith("/v1beta/openai/models")


@pytest.mark.parametrize("status, exc", [
    (401, ProviderAuthError),
    (403, ProviderAuthError),
    (404, ProviderModelNotFoundError),
    (429, ProviderRateLimitError),
])
@patch("erebos.providers.openai_compat.requests.post")
def test_chat_error_mapping(post, status, exc):
    post.return_value = _resp(status=status, headers={"Retry-After": "7"})
    with pytest.raises(exc) as info:
        OpenAICompatClient(**GEMINI)._chat("m", [{"role": "user", "content": "x"}])
    if status == 429:
        assert info.value.retry_after == 7


@patch("erebos.providers.openai_compat.requests.get")
@patch("erebos.providers.openai_compat.socket.socket")
def test_health_check_probes_443_for_https(sock_cls, get):
    sock = MagicMock()
    sock.connect_ex.return_value = 0
    sock_cls.return_value = sock
    get.return_value = _resp(payload={"data": []})
    status = OpenAICompatClient(**GEMINI).health_check()
    sock.connect_ex.assert_called_once_with(("generativelanguage.googleapis.com", 443))
    assert status.available is True
    assert status.endpoint == "https://generativelanguage.googleapis.com"


# --- base.py: constructing with an event bus ---------------------------------

def test_event_bus_construction_works():
    """base.py used EventEmitter without importing it: NameError with any bus."""
    c = OpenAICompatClient(base_url="http://localhost:8081", event_bus=MagicMock())
    assert c.event_emitter is not None
