# PR 草稿（issue 通过后使用）

- **Title**: `fix(sdk): handle bracketed IPv6 no_proxy entries`
- **Base**: `volcengine/OpenViking:main`（当前 `cd079c74`）
- **Head**: `liyihang866:review-fix-clean`（推送后）
- 复制分割线以下内容作为 PR body；提交前替换 `<issue-number>`，Human Involvement 两个选项只勾一个。

---

## Description

`AsyncHTTPClient.initialize()` raises `httpx.InvalidURL` when `no_proxy` /
`NO_PROXY` contains a bracketed IPv6 literal (`[::1]`, `[::1]:8080`,
`[fe80::1%eth0]`). Bracketed values are written machine-wide by some
Node/undici-based desktop apps, so the SDK can fail even though the OpenViking
server is reachable.

This change keeps `trust_env=True` and only reacts when client construction
fails with `InvalidURL` **and** at least one entry is a valid bracketed IPv6
literal. It then retries once with the brackets (and IPv6 zone) removed from
`no_proxy` / `NO_PROXY`; the original environment is restored in a `finally`
block, and the retry is serialized with a lock.

## Human Involvement

- [ ] A human participated in the implementation or review loop
- [ ] This PR was generated entirely by AI agents without human participation in the loop

> 你读过并理解每一行、能解释为什么丢 port/prefix、为什么加锁、3.8 的 zone 行为之后，再勾第一项。

## Related Issue

Fixes #<issue-number>

## Type of Change

- [x] Bug fix (non-breaking change that fixes an issue)

## Changes Made

- `sdk/python/openviking_sdk/client.py`: strip brackets (and IPv6 zone) from
  valid bracketed IPv6 `no_proxy` entries while constructing the client;
  restore the original environment in `finally`.
- Retry is gated by `_has_sanitizable_no_proxy()`, so a clean environment with
  an invalid base URL still raises `InvalidURL` without touching `os.environ`.
- Serialize the retry with a lock; document that the process-wide mutation is
  best-effort and only serialized among retries.
- Added `sdk/python/tests/test_no_proxy_ipv6.py` (8 test functions, 29 cases).

## Testing

- [x] I have added tests that prove my fix is effective or that my feature works
- [x] New and existing unit tests pass locally with my changes
- [x] I have tested this on the following platforms:
  - [ ] Linux
  - [x] macOS
  - [ ] Windows

Details:

- `sdk/python/tests` full suite: 235 passed on Python 3.8, 3.9, 3.10 and 3.12.
- `ruff check` and `ruff format --check` pass on both changed files.
- Manually checked against httpx 0.25.2 / 0.27.0 / 0.28.1.

## Checklist

- [x] My code follows the project's coding style
- [x] I have performed a self-review of my code
- [x] I have commented my code, particularly in hard-to-understand areas
- [ ] I have made corresponding changes to the documentation
- [x] My changes generate no new warnings
- [x] Any dependent changes have been merged and published

## Additional Notes

- Scope is intentionally limited to bracketed IPv6 literals. Bare IPv6 CIDR
  entries such as `fe80::/10` still fail and are tracked upstream in httpx
  #3221 / PR #3741.
- `[::1]:8080` loses its port, so the bypass covers every port of that
  address; `[::1]/128` and `[fe80::]/10` lose their prefix, so the bypass is
  narrowed to the single address. httpx cannot represent IPv6 literals with a
  port or prefix; this limitation is documented in the helper.
