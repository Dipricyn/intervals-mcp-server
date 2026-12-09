"""
Unit tests for the make_intervals_request function in intervals_mcp_server.server.

These tests focus on error handling, particularly the scenario where the API returns invalid JSON.
Mock classes are used to simulate httpx responses and client behavior.
"""

import asyncio
import gzip
import logging
import os
import pathlib
import sys
from json import JSONDecodeError

import httpx

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))
os.environ.setdefault("API_KEY", "test")
os.environ.setdefault("ATHLETE_ID", "i1")

from intervals_mcp_server import server  # pylint: disable=wrong-import-position
from intervals_mcp_server.api import client as api_client  # pylint: disable=wrong-import-position
from intervals_mcp_server.config import Config  # pylint: disable=wrong-import-position


def _mock_api_client(monkeypatch, handler):
    """Configure a real httpx client backed by a deterministic mock transport."""
    async def run():
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))

        async def get_client():
            return client

        monkeypatch.setattr(api_client, "_get_httpx_client", get_client)
        monkeypatch.setattr(
            api_client,
            "get_config",
            lambda: Config(
                api_key="test",
                athlete_id="i1",
                intervals_api_base_url="https://intervals.icu/api/v1",
                user_agent="test-agent",
            ),
        )
        return client

    return run


def _fit_bytes():
    return b"\x0e\x10" + bytes(6) + b".FIT" + bytes(16)


class MockBadJSONResponse:
    """
    Simulates an httpx response object that returns invalid JSON content.
    Used to test error handling for JSONDecodeError in make_intervals_request.
    """

    def __init__(self):
        self.content = b"bad"
        self.status_code = 200

    def raise_for_status(self):
        """Mock raise_for_status that does nothing."""
        return None

    def json(self):
        """Raise JSONDecodeError to simulate invalid JSON."""
        raise JSONDecodeError("Expecting value", "bad", 0)


class MockAsyncClient:
    """
    Simulates an httpx.AsyncClient for use in monkeypatching.
    Always returns a MockBadJSONResponse from get().
    """

    def __init__(self, *_args, **_kwargs):
        # Accept any arguments to match httpx.AsyncClient's interface
        self.is_closed = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        pass

    async def get(self, _url, **_kwargs):
        """Mock get method that returns MockBadJSONResponse."""
        return MockBadJSONResponse()

    async def request(self, *_args, **_kwargs):
        """Mock request method that returns MockBadJSONResponse."""
        return MockBadJSONResponse()

    async def aclose(self):
        """Simulate closing the AsyncClient."""
        self.is_closed = True


def test_make_intervals_request_bad_json(monkeypatch, caplog):
    """
    Test that make_intervals_request returns an error dict when the response contains invalid JSON.
    Ensures proper logging and error message content.
    """
    monkeypatch.setenv("API_KEY", "test")
    monkeypatch.setenv("ATHLETE_ID", "i1")
    # Reset the singleton so config picks up the monkeypatched env vars
    monkeypatch.setattr("intervals_mcp_server.config._config_instance", None)
    monkeypatch.setattr(server, "httpx_client", MockAsyncClient())
    monkeypatch.setattr(
        api_client,
        "get_config",
        lambda: Config(
            api_key="test",
            athlete_id="i1",
            intervals_api_base_url="https://intervals.icu/api/v1",
            user_agent="test-agent",
        ),
    )

    # Ensure the config singleton has an API key, regardless of test execution order
    from intervals_mcp_server.config import get_config  # pylint: disable=import-outside-toplevel
    monkeypatch.setattr(get_config(), "api_key", "test")

    with caplog.at_level(logging.ERROR):
        result = asyncio.run(server.make_intervals_request("/bad"))

    assert result["error"] is True
    assert "Invalid JSON in response" in result["message"]


def test_download_activity_fit_file_decompresses_gzip(monkeypatch):
    fit_content = _fit_bytes()
    request_urls = []

    def handler(request):
        request_urls.append(str(request.url))
        return httpx.Response(
            200,
            content=gzip.compress(fit_content),
            headers={"Content-Type": "application/gzip"},
        )

    async def run():
        client = await _mock_api_client(monkeypatch, handler)()
        try:
            return await api_client.download_activity_fit_file("a123")
        finally:
            await client.aclose()

    result = asyncio.run(run())

    assert result == fit_content
    assert request_urls == ["https://intervals.icu/api/v1/activity/a123/file"]


def test_download_activity_fit_file_handles_http_and_gzip_errors(monkeypatch):
    responses = [
        httpx.Response(404, json={"message": "Activity not found"}),
        httpx.Response(200, content=b"\x1f\x8bnot-gzip", headers={"Content-Type": "application/gzip"}),
    ]

    def handler(_request):
        return responses.pop(0)

    async def run():
        client = await _mock_api_client(monkeypatch, handler)()
        try:
            http_error = await api_client.download_activity_fit_file("missing")
            gzip_error = await api_client.download_activity_fit_file("broken")
            return http_error, gzip_error
        finally:
            await client.aclose()

    http_error, gzip_error = asyncio.run(run())

    assert http_error["error"] is True
    assert http_error["status_code"] == 404
    assert gzip_error["error"] is True
    assert "gzip" in gzip_error["message"].lower()


def test_upload_activity_fit_file_sends_multipart_without_json_content_type(monkeypatch):
    fit_content = _fit_bytes()
    captured_requests = []

    def handler(request):
        captured_requests.append(request)
        return httpx.Response(201, json={"id": "activity-1"})

    async def run():
        client = await _mock_api_client(monkeypatch, handler)()
        try:
            return await api_client.upload_activity_fit_file(
                athlete_id="i1",
                filename="morning.fit",
                file_content=fit_content,
                params={"name": "Morning ride", "external_id": "watch-1"},
            )
        finally:
            await client.aclose()

    result = asyncio.run(run())

    request = captured_requests[0]
    content_type = request.headers["Content-Type"]
    assert result == {"id": "activity-1"}
    assert request.method == "POST"
    assert str(request.url) == (
        "https://intervals.icu/api/v1/athlete/i1/activities"
        "?name=Morning+ride&external_id=watch-1"
    )
    assert content_type.startswith("multipart/form-data; boundary=")
    assert "application/json" not in content_type
    assert b'name="file"; filename="morning.fit"' in request.content
    assert fit_content in request.content
