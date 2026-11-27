# Issue 草稿（对齐 GitHub Issue Form 字段）

- **Title**: `[Bug]: Python SDK fails to initialize when NO_PROXY contains bracketed IPv6 literals`
- **Labels**: `bug`
- **Issue Origin**: 选 “Observed or reproduced in a real environment”
- 使用方式：在 GitHub 的 Bug Report 表单里逐项粘贴下面各节内容；或用整段 body 通过 API 创建（字段标题与表单生成的一致）。

---

### Issue Origin

Observed or reproduced in a real environment

### Bug Description

`AsyncHTTPClient.initialize()` raises `httpx.InvalidURL` when `no_proxy` / `NO_PROXY`
contains a bracketed IPv6 literal such as `[::1]`. The SDK never gets a usable
HTTP client, even though the OpenViking server itself is reachable.

### Steps to Reproduce

1. Set `NO_PROXY='[::1]'`.
2. Construct and initialize `AsyncHTTPClient` (script below).
3. Observe `httpx.InvalidURL: Invalid port: ':1]'`.

### Expected Behavior

`initialize()` should not crash on a bracketed IPv6 literal. Acceptable options:

1. Tolerate the form while constructing the client: temporarily strip the
   brackets (and restore the environment afterwards), keeping `trust_env=True`
   so proxies and CA settings still work.
2. Fail fast with an actionable error that names the offending entry, instead
   of surfacing a raw `httpx.InvalidURL`.

### Actual Behavior

Client construction fails with:

```
httpx.InvalidURL: Invalid port: ':1]'
```

The same happens for `[::1]:8080`, `[::1]/128` and `[fe80::1%eth0]`.

### Minimal Reproducible Example

```python
import asyncio
from openviking_sdk import AsyncHTTPClient

async def main():
    client = AsyncHTTPClient(url="http://127.0.0.1:1933")
    await client.initialize()
    await client.close()

asyncio.run(main())
```

Run with:

```bash
NO_PROXY='[::1]' python repro.py
```

### Error Logs

```shell
httpx.InvalidURL: Invalid port: ':1]'
```

### OpenViking Version

main (source checkout; `sdk/python/openviking_sdk/client.py` at `cd079c74`)

### Python Version

3.12 (also reproduced on 3.8.20, 3.9 and 3.10)

### Operating System

macOS

### Model Backend

Other

### Additional Context

**Root cause.** httpx reads `no_proxy` when `trust_env=True`. For `[::1]`,
`is_ipv6_hostname()` does not recognize the bracketed form, so httpx builds the
pattern `all://*[::1]`, and `URLPattern` fails to parse it. This is an httpx
parsing issue, but it makes the SDK unusable because a process-wide environment
variable set by unrelated software is enough to break client construction.

**Why bracketed literals appear in practice.** Bracketed IPv6 is not the
curl-standard form (curl says "should then be given without enclosing
brackets"), but Node/undici-based tooling compares against WHATWG
`URL.hostname`, which keeps the brackets, so some desktop apps append `[::1]`
to the machine-wide `NO_PROXY` for every child process. See the discussion in
https://github.com/encode/httpx/pull/3741 (comment from 2026-10-24). Users
cannot always remove that entry.

**Scope / non-goals.** This issue is only about bracketed literals. Bare IPv6
CIDR entries such as `fe80::/10` still crash httpx and are tracked upstream in
https://github.com/encode/httpx/issues/3221 (and the unmerged PR #3741); this
issue does not propose changing CIDR semantics.

**Not #2113.** The traceback in issue #2113 is in the embedder path
(`openviking/models/embedder/volcengine_embedders.py` →
`volcenginesdkarkruntime`), not in `sdk/python`'s `AsyncHTTPClient`. This issue
is scoped to client construction in the Python SDK.

**Not `trust_env=False`.** That would bypass proxy/CA configuration for
everyone; the SDK should keep honoring the environment.
