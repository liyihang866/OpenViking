# Copyright (c) 2026 Beijing Volcano Engine Technology Co., Ltd.
# SPDX-License-Identifier: AGPL-3.0

import os

import pytest
from openviking_sdk import AsyncHTTPClient, SyncHTTPClient
from openviking_sdk.client import _sanitized_no_proxy_env


@pytest.mark.parametrize(
    "value, expected",
    [
        ("[::1]", "::1"),
        (
            "localhost,[fd8b:4f84:7d32:99::1],example.com",
            "localhost,fd8b:4f84:7d32:99::1,example.com",
        ),
        ("[::ffff:127.0.0.1]", "::ffff:127.0.0.1"),
        ("[localhost]", "[localhost]"),
        ("localhost,127.0.0.1", "localhost,127.0.0.1"),
    ],
)
def test_sanitized_no_proxy_env_strips_bracketed_ipv6(monkeypatch, value, expected):
    monkeypatch.setenv("no_proxy", value)
    with _sanitized_no_proxy_env():
        assert os.environ["no_proxy"] == expected
    # The original value is restored afterwards.
    assert os.environ["no_proxy"] == value


def test_sanitized_no_proxy_env_restores_on_error(monkeypatch):
    monkeypatch.setenv("NO_PROXY", "[::1]")
    with pytest.raises(RuntimeError):
        with _sanitized_no_proxy_env():
            assert os.environ["NO_PROXY"] == "::1"
            raise RuntimeError("boom")
    assert os.environ["NO_PROXY"] == "[::1]"


@pytest.mark.asyncio
@pytest.mark.parametrize("client_type", [AsyncHTTPClient, SyncHTTPClient])
async def test_initialize_with_bracketed_ipv6_no_proxy(monkeypatch, client_type):
    # httpx 0.28 raises "InvalidURL: Invalid port: ':1]'" when no_proxy
    # contains a bracketed IPv6 literal such as [::1].
    monkeypatch.setenv("no_proxy", "[::1]")
    monkeypatch.setenv("NO_PROXY", "[fd8b:4f84:7d32:99::1]")
    client = client_type(url="http://127.0.0.1:1933", api_key="test-key")
    async_client = client if client_type is AsyncHTTPClient else client._async_client
    try:
        if client_type is AsyncHTTPClient:
            await client.initialize()
        else:
            client.initialize()
        assert async_client._http is not None
    finally:
        await async_client.close()
    # initialize() must not rewrite the process environment.
    assert os.environ["no_proxy"] == "[::1]"
    assert os.environ["NO_PROXY"] == "[fd8b:4f84:7d32:99::1]"


@pytest.mark.asyncio
@pytest.mark.parametrize("client_type", [AsyncHTTPClient, SyncHTTPClient])
async def test_initialize_with_plain_proxy_env_unchanged(monkeypatch, client_type):
    # Entries without brackets must pass through untouched, and proxy
    # settings for other hosts must keep working via trust_env.
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:9999")
    monkeypatch.setenv("no_proxy", "localhost,127.0.0.1")
    client = client_type(url="http://127.0.0.1:1933", api_key="test-key")
    async_client = client if client_type is AsyncHTTPClient else client._async_client
    try:
        if client_type is AsyncHTTPClient:
            await client.initialize()
        else:
            client.initialize()
        assert async_client._http is not None
    finally:
        await async_client.close()
    assert os.environ["http_proxy"] == "http://127.0.0.1:9999"
    assert os.environ["no_proxy"] == "localhost,127.0.0.1"
