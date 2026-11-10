# Copyright (c) 2026 Beijing Volcano Engine Technology Co., Ltd.
# SPDX-License-Identifier: AGPL-3.0

import os
import threading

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
        # A port suffix is dropped: httpx has no per-port no_proxy
        # matching, and "::1:8080" would be read as a different address.
        ("[::1]:8080", "::1"),
        ("[::1]:8080,localhost", "::1,localhost"),
        # Zone IDs survive; a CIDR prefix is dropped (httpx has no IPv6
        # CIDR mounts, and "::1/128" still crashes it).
        ("[fe80::1%eth0]", "fe80::1%eth0"),
        ("[::1]/128", "::1"),
        # Malformed entries are left alone, never rewritten.
        ("[:]", "[:]"),
        ("[::1],[::ffff:127.0.0.1]", "::1,::ffff:127.0.0.1"),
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
async def test_initialize_with_plain_proxy_env_honored(monkeypatch, client_type):
    # Entries without brackets must pass through untouched, and proxy
    # settings for other hosts must keep working via trust_env: the
    # http:// mount must point at the proxy, so this fails if the fix
    # ever regresses to trust_env=False.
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
        patterns = {pattern.pattern for pattern in async_client._http._mounts}
        assert "http://" in patterns
    finally:
        await async_client.close()
    assert os.environ["http_proxy"] == "http://127.0.0.1:9999"
    assert os.environ["no_proxy"] == "localhost,127.0.0.1"


@pytest.mark.asyncio
@pytest.mark.parametrize("client_type", [AsyncHTTPClient, SyncHTTPClient])
@pytest.mark.parametrize(
    "env",
    [
        {"no_proxy": "[::1]:8080"},
        {"NO_PROXY": "[::1]"},
        {"no_proxy": "localhost,[::1],[fe80::1%eth0],example.com"},
    ],
)
async def test_initialize_with_bracketed_ipv6_no_proxy_variants(monkeypatch, client_type, env):
    # Port suffixes, NO_PROXY-only setups and multi-entry lists must all
    # initialize, restore the environment, and still bypass the proxy
    # for ::1 (a naive "[::1]:8080" -> "::1:8080" would mount the wrong
    # address instead).
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    for key in ("no_proxy", "NO_PROXY"):
        if key not in env:
            monkeypatch.delenv(key, raising=False)
    client = client_type(url="http://127.0.0.1:1933", api_key="test-key")
    async_client = client if client_type is AsyncHTTPClient else client._async_client
    try:
        if client_type is AsyncHTTPClient:
            await client.initialize()
        else:
            client.initialize()
        assert async_client._http is not None
        mounts = {
            pattern.pattern: transport for pattern, transport in async_client._http._mounts.items()
        }
        assert "all://[::1]" in mounts and mounts["all://[::1]"] is None
        if "fe80::1" in "".join(env.values()):
            assert "all://[fe80::1%eth0]" in mounts and mounts["all://[fe80::1%eth0]"] is None
    finally:
        await async_client.close()
    for key, value in env.items():
        assert os.environ[key] == value


def test_initialize_with_bracketed_ipv6_no_proxy_concurrent(monkeypatch):
    # Threads initializing at once must all succeed: the sanitized retry
    # holds a lock, so no thread can observe the process environment
    # half-restored while another thread is building its client.
    monkeypatch.setenv("no_proxy", "[::1]")
    errors: list[BaseException] = []

    def _init_once() -> None:
        try:
            client = SyncHTTPClient(url="http://127.0.0.1:1933", api_key="test-key")
            try:
                client.initialize()
            finally:
                client.close()
        except BaseException as exc:  # noqa: BLE001 - collected for the assertion
            errors.append(exc)

    threads = [threading.Thread(target=_init_once) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert not errors
    assert os.environ["no_proxy"] == "[::1]"
