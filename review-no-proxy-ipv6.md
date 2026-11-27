# OpenViking `fix/sdk-no-proxy-ipv6` 代码审查

- 审查对象：`liyihang866/OpenViking` 分支 `fix/sdk-no-proxy-ipv6`，HEAD `907b9429`（两个 commit：`7c539636`、`907b9429`）
- 基线：`3fab1705`（merge-base），`origin/main` 已前进到 `e8fe0469`（9 个 commit），但 `sdk/python/openviking_sdk/client.py` 自基线未变
- 改动：`sdk/python/openviking_sdk/client.py` +75/−1，新增 `sdk/python/tests/test_no_proxy_ipv6.py` 163 行，合计 238 insertions
- 审查方式：逐行读 diff；在隔离 venv 里用 httpx 0.25.2 / 0.27.0 / 0.28.1 / 1.0.dev6 复现；在 Python 3.8 / 3.9 / 3.10 / 3.12 下跑 CI 同款命令；对照上游 issue #2113、httpx #3221 / PR #3741、curl 的 NO_PROXY 语义、`CONTRIBUTING.md` 与 PR/issue 模板
- 审查期间**没有修改分支，也没有 push 任何东西**


> **2026-11-11 后续更新**：本文审查的是旧提交 `907b9429`。之后已在本地 `review-fix-clean`（基于 upstream `cd079c74`）修复 B1/B3/H1/H2/H4/H5，最终提交为 `06ec05c0`，四版本各 `235 passed`。仍未 push 新提交、未开 issue/PR；B2（#2113 是 embedder/Ark SDK 路径，scope 不同）与 B4（先开 issue）仍按流程处理。PR/issue 文本见 `pr-draft.md`、`issue-draft.md`。

## 0. 结论先行

**现在不能开 PR。** 但原因不是“代码写得很烂”，而是三件具体的事：

1. **Python 3.8 的 CI 必红**：`sdk-python-tests` matrix 明确含 3.8，当前测试在该版本是 `3 failed / 20 passed`。上游不可能合一个 CI 红的 PR。
2. **补丁的“卖点”和上游 issue #2113 对不上，而且修的是另一个 client**：用 #2113 里那条真实 `no_proxy` 环境变量跑，你的分支**仍然崩溃**（`InvalidURL: Invalid port: ':'`）；更关键的是，#2113 的 traceback 落在 `openviking/models/embedder/volcengine_embedders.py` → `volcenginesdkarkruntime.Ark`（Ark SDK 自己的 httpx client），**不是 `sdk/python` 的 `AsyncHTTPClient`**。如果 PR 里写 “fixes #2113”，维护者一跑就穿帮；而且 #2113 的维护者已经明确拒绝过“改代理语义的 workaround”。
3. **代码注释和 commit message 里有一处事实错误**：“httpx has no per-port no_proxy matching” 是错的——httpx 对 hostname 是支持 `host:port` 精确匹配的（实测见 §2），只是 IPv6 字面量没法带端口。把 `[::1]:8080` 剥成 `::1` 会把“只绕过 8080”扩大成“绕过 ::1 的所有端口”，这个语义扩大必须在注释/PR 里说清楚，而不是用一个错误论据带过。

除此之外，还有流程上的硬门槛：`CONTRIBUTING.md` 要求影响 SDK/配置语义的变更**先开 issue/discussion 拿到方向认可**；目前上游没有对应 issue，你也没有和 Client/SDK owner（`@zhoujh01`、`@t0saki`、`@ehz0ah`）对过口径。

**建议路径**：先在本地修掉 §3 的三处硬伤（约 1–2 小时）→ 用 §9 的草稿开 issue → 等 owner 表态“可以做、scope 是括号形式” → rebase 到最新 main → 再开 PR。如果 owner 说“不该改语义”，退到 §11 的 Plan B（fail-fast 报错），也比现在这个 PR 有生路。

**代码本身评价**：中上。防御性设计、测试覆盖、async/sync 双路径、并发用例都看得出是认真做的；问题集中在“范围定位”和“事实表述”，属于可修复，不是重写。你的不放心是对的——但不放心的点应该放在 scope 和流程，而不是“我是不是不会写代码”。

> 我另做了一轮独立对抗性复审（不看我的结论、独立搭建环境验证）：§3 的阻断项全部被独立复现；此外还发现一条我第一轮漏掉的——那个 8 线程并发测试**并没有真正制造并发**（见 §4 H2），锁的“线程安全”声明目前没有测试支撑。

---

## 1. 这个补丁到底做了什么

### 1.1 触发链（已逐步验证）

`AsyncHTTPClient.initialize()` 构造 `httpx.AsyncClient(**client_kwargs)` 时没有传 `trust_env=False`，所以 httpx 会读环境变量：

1. `httpx._utils.get_environment_proxies()` 读 `no_proxy` / `NO_PROXY`；
2. 对 `[::1]`，它先 `hostname.split("/")[0]`，再用 `is_ipv6_hostname()` 判断——`[::1]` **不**被识别为 IPv6（因为带了括号），走 else 分支；
3. 生成 pattern `all://*[::1]`，`URLPattern` 解析时报 `InvalidURL: Invalid port: ':1]'`；
4. 异常从 `AsyncClient.__init__` 冒出，SDK 直接初始化失败。

对裸 `::1`，httpx 识别为 IPv6，生成 `all://[::1]`，是合法的；对 IPv6 CIDR（`fe80::/10`），httpx 把它当 IPv6 地址，生成 `all://[fe80::/10]`，同样 crash。**根因在 httpx，不在 OpenViking**，但 OpenViking 会把一个和它无关的环境变量变成“SDK 不可用”。

### 1.2 补丁的做法

`sdk/python/openviking_sdk/client.py`：

- L196–198：`_BRACKETED_IPV6_ENTRY_RE` 匹配 `[addr]`、`[addr]:port`、`[addr]/prefix`；
- L207–221：`_sanitize_no_proxy_entry()` 先用 `ipaddress.IPv6Address()` 校验，合法才去掉括号返回裸地址，非法原样返回（所以 `[localhost]`、`[:]` 不会被误改）；端口和前缀被丢掉；
- L224–247：`_sanitized_no_proxy_env()` 上下文管理器，只处理含 `[` 的 `no_proxy`/`NO_PROXY`，`finally` 还原原值；
- L204：`_NO_PROXY_RETRY_LOCK` 串行化重试；
- L508–517：第一次正常构造，捕获 `httpx.InvalidURL` 后加锁 + 在清理过的环境里再构造一次。

行为矩阵：

| `no_proxy` 值 | 修前 | 修后（本分支） |
|---|---|---|
| `[::1]` | InvalidURL crash | OK，mount `all://[::1]`，环境还原 |
| `[::1]:8080` | crash | OK，但变成 `::1`（**所有端口**绕过） |
| `[::1]/128` | crash | OK，前缀被丢 |
| `[fe80::1%eth0]` | crash | 3.12 OK；**3.8 仍 crash**（见 §3） |
| `[localhost]` | OK（httpx 不崩） | 原样保留，OK |
| 裸 `::1` | OK | 原样保留，OK |
| `fe80::/10`（CIDR） | crash | **仍 crash**（不在本补丁范围） |

---

## 2. 实测证据（都可复现）

### 2.1 httpx 崩溃面

隔离环境：`/tmp/ov-venv`（Python 3.12 + httpx 0.28.1 + SDK editable + ruff）、`/tmp/hx-0.25.2`、`/tmp/hx-0.27.0`、`/tmp/ov38`（3.8.20）、`/tmp/ov3.9`、`/tmp/ov3.10`。

| 环境变量 | httpx 0.25.2 | httpx 0.27.0 | httpx 0.28.1 | 本分支 initialize |
|---|---|---|---|---|
| `no_proxy=[::1]` | crash | crash | crash | OK |
| `no_proxy=[::1]:8080` | crash | crash | crash | OK（丢端口） |
| `no_proxy=[::1]/128` | crash | crash | crash | OK（丢前缀） |
| `no_proxy=[fe80::1%eth0]` | crash | crash | crash | 3.12 OK / 3.8 crash |
| `no_proxy=fe80::/10` | crash | crash | crash | **crash** |
| `no_proxy=[localhost]` | OK | OK | OK | OK |
| `no_proxy=::1` | OK | OK | OK | OK |
| `no_proxy=127.0.0.1` | OK | OK | OK | OK |
| `NO_PROXY="[::1]"` | crash | crash | crash | OK |
| URL 形式 `http://[::1]:8080` | OK | OK | OK | OK（本来就不崩） |

补充：

- 0.25.2 与 0.28.1 对 `[fe80::1%eth0]/64` 都 crash；
- 裸 `fe80::1%eth0` 在 3.12 的 httpx 上能 mount（`all://[fe80::1%eth0]`），但 **Python 3.8 的 `ipaddress` 不认 zone ID**，见 §3；
- httpx 最新稳定版仍是 **0.28.1**（2024-12-06）。1.0.dev6（2026-08-31）里 `httpx.AsyncClient` 已经没有了，`httpx.Client()` 对这些 env 不崩，但它是 pre-release，SDK 的 `httpx>=0.25.0` 不能依赖它。

### 2.2 “per-port” 的事实核对（重要）

`no_proxy="example.com:8080"` 时，httpx 生成 `all://*example.com:8080`；设 `http_proxy=http://127.0.0.1:9999` 后实测：

- `client._transport_for_url(URL("http://example.com:8080"))` → `AsyncConnectionPool`（**直连**，被 no_proxy 命中）
- `client._transport_for_url(URL("http://example.com:9090"))` → `AsyncHTTPProxy(127.0.0.1:9999)`（走代理）

所以 **httpx 是支持 host:port 精确匹配的**。真正无法表达的是“IPv6 字面量 + 端口”这种组合（`all://[::1]:8080` 会被 URL 解析当歧义）。`client.py` L190–194、commit body 里的 “httpx has no per-port no_proxy matching” 必须改写，否则懂 httpx 的 reviewer 会直接质疑整份补丁的可靠性。

### 2.3 上游 issue #2113 复现

#2113（2026-05-18，closed）里的原始 env：

```
no_proxy="::1,fe80::/10,fd00::/8,33.0.0.0/8,2605:340:CD00::/40,64:ff9b::/96,64:ff9b:1::/48"
```

用这个 env 跑本分支的 client：

```
STILL FAILS: InvalidURL Invalid port: ':'
```

混合 `[::1],fe80::/10` 也失败；单独 `[::1]` 成功；失败后环境变量都能还原。

也就是说：**本补丁覆盖的是“括号字面量”，不是 #2113 的“裸 IPv6 CIDR”**。#2113 里维护者 qin-ctx 的定性是：Ark SDK 默认 httpx client 解析 IPv6 CIDR 崩溃；明确拒绝 #2121 的 `trust_env=False` 方案（会破坏代理/CA 环境）；并说 “OpenViking 这边暂时不会合入会改变代理语义的 workaround”。你在 PR 里如果声称修 #2113，等于撞在枪口上。

### 2.4 3.8 CI 实测

CI（`.github/workflows/pr.yml` L183–226）的 `sdk-python-tests`：

- matrix：3.8 / 3.9 / 3.10 / 3.12
- install：`pip install -e sdk/python "pytest<8" "pytest-asyncio<0.22"`
- run：`pytest -q sdk/python/tests -o addopts='' --ignore test_legacy_shims.py --ignore test_main_package_exports.py`
- 3.8 还额外 build wheel 并 import
- path filter（`.github/scripts/ci_plan.py:67`）：`^sdk/python/|^\.github/workflows/pr\.yml$` 会触发

本地 3.8.20 跑 `test_no_proxy_ipv6.py`：

```
3 failed, 20 passed
FAILED test_initialize_with_bracketed_ipv6_no_proxy_variants[...env2...]  (async + sync 各一)
FAILED test_sanitized_no_proxy_env_strips_bracketed_ipv6[[fe80::1%eth0]-fe80::1%eth0]
```

原因：`ipaddress.IPv6Address("fe80::1%eth0")` 在 3.8 抛 `AddressValueError`（zone ID 支持是 3.9 才加的）。于是 sanitizer 把 entry 原样返回，第一次构造失败，重试还是同一个值，继续 crash。3.9 / 3.10 / 3.12 全绿（各 23 passed）。

py3.12 全量 SDK 套件：`229 passed, 2 warnings`（CI 同命令）。两个改动文件 `ruff check` / `ruff format --check` 通过（root pyproject：line-length 100、target py310、select E,W,F,I,C,B）。

### 2.5 版本/生态补充

- httpx issue #3221（2024-06-12，open）是 **IPv6 CIDR / prefix** 的问题；PR #3741（2026-01-06 开，2026-10-30 还有更新，未合并）只修 CIDR。我拉了 PR head `83d203a` 实测：**`[::1]` 仍然 InvalidURL**，CIDR 能构造了。
- PR #3741 的讨论里，2026-10-24 用户 Howard-Jerry 提到某桌面应用会为所有子进程全局追加 `[::1]`（undici 的 matcher 需要带括号的 hostname）。这是“括号形式在真实世界存在”的直接证据，也是你这个补丁**唯一站得住的真实场景**：不是用户手滑，而是别的软件写进来的环境变量，SDK 却因此起不来。
- curl 文档明确：`NO_PROXY` 里的 IPv6 “should then be given without enclosing brackets”，且 7.86+ 支持 CIDR。也就是说括号形式**不是标准写法**，但确实存在。
- 上游目前没有 liyihang866 的 PR；`origin/main` 比你的 base 多 9 个 commit，但 `client.py` 没动，rebase 不会冲突。

---

## 3. 阻断项（不改完不要开 PR）

### B1（Blocker）Python 3.8 CI 红

**现状**：3.8 上 3 个测试失败（见 §2.4）。SDK 的 `pyproject.toml` 明确 `requires-python >=3.8`、classifiers 含 3.8，CI 也真的跑 3.8。这不是“可忽略的旧版本”。

**可选修法**（二选一，推荐 A）：

A. 统一剥掉 zone ID，让 3.8 也能清洗：

```python
address = match.group("address").split("%", 1)[0]
try:
    ipaddress.IPv6Address(address)
except ValueError:
    return entry
return address
```

同时把测试 L29 的期望从 `"fe80::1%eth0"` 改成 `"fe80::1"`，L133 的 mount 断言从 `all://[fe80::1%eth0]` 改成 `all://[fe80::1]`，并加一句注释：zone ID 只有 3.9+ 的 ipaddress 支持，而 httpx 的 no_proxy 本来也无法表达 zone，所以统一丢弃。

B. 干脆不支持 zone：sanitizer 遇到 `%` 直接返回原 entry，测试里删掉 zone 用例。缺点是“括号 + zone”这个组合仍然 crash，补丁的“不再 crash”承诺要加限定词——reviewer 大概率会问“为什么这个不修”。

**注意**：不要在 sanitizer 里写 `sys.version_info` 分支，那会把测试矩阵变成两套行为，维护成本更高。统一剥 zone 更干净。

> 我已把 A 方案在临时 worktree（`/tmp/ov-fix-check`，基于你的 `907b9429`）上打过一遍并验证：该测试文件在 3.8 / 3.9 / 3.10 / 3.12 全部 **23 passed**；3.8 与 3.12 的 CI 同款全量套件各 **229 passed**；`ruff check` + `ruff format --check` 通过。这段改动可以直接照搬，不需要再猜。

### B2（Blocker）scope 与 #2113 不符，且引用 #3221 不准确

- 你的补丁修不了 #2113 的 env（§2.3），所以 **PR 标题/正文/关联 issue 都不能写成 “fix #2113”**。
- 更根本的是：#2113 的 traceback 在 `openviking/models/embedder/volcengine_embedders.py` 里通过 `volcenginesdkarkruntime.Ark` 构造 Ark 自己的 httpx client，**不是** `sdk/python/openviking_sdk/client.py` 这个 `AsyncHTTPClient`。它们只是共享同一个“进程里的 `no_proxy`”和同一个 httpx 解析 bug，修复点不同。PR 里要把这句话写清楚，否则 reviewer 会问“你改 SDK 怎么修 embedder”。
- `client.py` L510–514 注释说 “httpx #3221”，但 #3221 是 IPv6 CIDR/prefix，和括号字面量不是同一个问题。要么不写 issue 号，要么写 “httpx #3221（CIDR）与 PR #3741（讨论里提到括号形式）”，不要张冠李戴。
- 正确的 scope 表述：**“tolerate bracketed IPv6 literals written by Node/undici-style tooling into NO_PROXY, so the SDK no longer fails to initialize”**。CIDR 明确写成 “not addressed; tracked upstream in #3221”。
- 这条如果不改，reviewer 的第一反应会是“作者没搞清楚自己修的是什么”，后面代码写得再好也会被压。

### B3（Blocker）事实错误：per-port 注释 + 丢端口的语义扩大

两处要改：

1. `client.py` L190–194 的注释：删掉 “httpx has no per-port no_proxy matching”；改成类似：

   > For hostnames httpx can match a port (e.g. `example.com:8080`), but it cannot express a port on an IPv6 literal (`all://[::1]:8080` is ambiguous), so `[::1]:8080` is reduced to `::1`. This intentionally widens the bypass from one port to all ports of that address; it only applies while constructing the client in an environment that previously crashed outright.

2. commit `907b9429` 的 body 同一句话也要改。PR squash 时用新 message；如果保留两个 commit，就在 PR 前 `git commit --amend` / rebase reword。

3. commit message 里还有三处与实测不符，squash 时一并改掉：
   - `7c539636` 说 “httpx 0.28 raises...” —— 0.25.2 / 0.27.0 同样崩，不是 0.28 独有；
   - `907b9429` 说三种形式 “no longer crash” —— `[fe80::1%eth0]` 在 3.8 仍然 crash（见 B1）；
   - `907b9429` 说 “clean environments never take the sanitized path” —— `except InvalidURL` 不区分来源，`base_url` 非法时干净环境也会进重试（见 H1）。

“丢端口 = 扩大绕过范围”是事实，不用回避；主动写出来反而显得可靠。真正不能接受的是用错误论据把它说成“没有区别”。

### B4（Blocker，流程）没有 issue

`CONTRIBUTING.md`：影响 “public REST, SDK, CLI... semantics” 的变更，必须先有 issue/discussion 的方向认可。这不是形式主义——#2113 已经证明维护者对“改代理语义”敏感。

顺序建议：

1. 修完 B1/B3/H1；
2. 用 §9 的草稿开 issue（标题 `[Bug]: Python SDK fails to initialize when NO_PROXY contains bracketed IPv6 literals`）；
3. 等 `@zhoujh01` / `@t0saki` / `@ehz0ah` 里至少一位说“可以做”；
4. 再 rebase + PR，PR 里 `Related Issue` 链过去。

如果 issue 被拒，不要硬开 PR；转 §11 的 Plan B 或收手。

---

## 4. 高优先级（PR 前应修）

### H1 `except httpx.InvalidURL` 捕获过宽

L508–517：任何 `InvalidURL`（包括 `base_url` 非法、用户传了坏 URL）都会触发“加锁 + 清理 env + 重建一次”。如果 env 本来没有括号，这次重建纯属浪费；更糟的是，它会短暂改写进程环境，只为了一个和 no_proxy 无关的错误。

最小修法：重试前先确认 env 里真的有括号：

```python
except httpx.InvalidURL:
    if not any("[" in (os.environ.get(k) or "") for k in ("no_proxy", "NO_PROXY")):
        raise
    with _NO_PROXY_RETRY_LOCK:
        with _sanitized_no_proxy_env():
            self._http = httpx.AsyncClient(**client_kwargs)
```

更干净的修法是“先 sanitize、再构造”，彻底去掉 try/except：

```python
if _needs_no_proxy_sanitizing():          # 预检，无括号时返回 False
    with _NO_PROXY_RETRY_LOCK, _sanitized_no_proxy_env():
        self._http = httpx.AsyncClient(**client_kwargs)
else:
    self._http = httpx.AsyncClient(**client_kwargs)
```

这样 `base_url` 的 InvalidURL 会原样抛出，不会被误吞；也不会白构造一次。代价是多一个 helper（约 8 行），但换来的行为更可解释。

> 独立复审用一个 instrumented `Lock` 实测：干净环境 + `AsyncHTTPClient(url="http://[::1").initialize()` 确实进入了重试锁（lock enter count = 1），而不是像注释说的 “clean environments never take this path”。所以这不是理论风险，是当前代码的真实行为。

### H2 进程级 `os.environ` 突变的第三方并发窗口

`_sanitized_no_proxy_env()` 改的是**整个进程**的 `os.environ`。你的锁只串行化“本 SDK 的 initialize 重试”，但同一进程里其它线程/库（日志、OTel、另一个 SDK）在 CM 窗口内读 `no_proxy`，会看到“去掉括号”的临时值。窗口很短（一次 `AsyncClient()` 构造），但不是零。

现实评估：这比“SDK 直接崩”好得多，且 httpx 没有提供“只对本次构造生效”的 no_proxy 参数（`trust_env=False` 被维护者明确否过）。所以这个方案可以接受，但必须：

- 在 docstring/PR 里明说这是 process-wide、短窗口、只在原本会 crash 的路径上发生；
- `finally` 还原（已有）；
- 不要把它包装成“线程安全”的银弹——你锁住的只是自己的重试，锁不住别人读 env。

如果 reviewer 追问，可以提出备选：捕获后抛一个带修复建议的 `ValueError`（Plan B），完全不改 env。另一个理论上更干净的方案是 `trust_env=False` + 自己从（清洗后的）环境构造 mounts，并显式处理代理和 `SSL_CERT_FILE`/`SSL_CERT_DIR`——但这是在重新实现 httpx 的 env 语义，正是 #2121 被拒的原因，代码量和风险都更大，不建议在没有 owner 背书时做。

**而且，现有“并发测试”没有真正测到并发。** `SyncHTTPClient.initialize()` 走 `run_async()`，而 `run_async` 把 coroutine 投递到一个进程级共享 worker loop/thread（`sdk/python/openviking_sdk/_utils.py:65` 的 `_get_worker_loop()` + `run_coroutine_threadsafe`）。8 个 Python 线程只是把 8 个 coroutine 排到同一个 worker 上串行执行；独立复审用 instrumented `threading.get_ident()` 记录到所有 client 构造都发生在同一个线程 id 上，并且**把 `_NO_PROXY_RETRY_LOCK` 删掉后这个测试仍然 0 errors**。

所以：

- 锁目前没有被测试证明任何东西；
- 注释里 “a concurrent initialize() can never observe the process environment half-restored” 不成立——锁只能挡住“重试者”，挡不住任何读 env 的第三方线程；
- `join(timeout=30)` 返回值被忽略，线程卡死时测试也可能“通过”。

修法：要么删掉“线程安全”的 claim，把注释限定为“串行化本 SDK 的重试”；要么写一个真正并发的测试（多个线程各自 `asyncio.run(...)` / 独立 loop 调用 `AsyncHTTPClient.initialize()`，用 barrier 对齐，并断言 `not thread.is_alive()`）。不要保留一个看起来很强、实际没测到并发点的测试——reviewer 一旦发现，比没有测试更伤。

### H3 行数 238 > CONTRIBUTING 的 200 优先线

CONTRIBUTING 的表述是 ≤100 行优先、≤200 行次优先，不是硬门槛；但 238 行 + 一个 workaround，reviewer 的心理门槛会更高。可压缩的地方：

- 测试 L12–34 的参数表有 8 组，去掉与核心行为重复的 2–3 组；
- `test_initialize_with_plain_proxy_env_honored` 与 variants 有重叠，可合并；
- helper 的注释偏长（但注释本身是加分项，不建议为行数牺牲）。

不建议为了压行数删掉并发用例——那是这个补丁最有说服力的测试。

### H4 文档/版本表述

L209–211 docstring 说 “so httpx 0.28 can parse it”，但 0.25/0.27 同样崩，SDK 的依赖是 `httpx>=0.25.0`。改成 “so httpx (0.25–0.28) can parse it” 或 “so current httpx releases can parse it”。

L224–229 docstring 说 “httpx 0.28 cannot parse...”，同理。

### H5 混合括号 + CIDR 仍然崩，必须写成已知限制

`no_proxy="[::1],fe80::/10"` 实测仍 `InvalidURL`（§2.3）。这不是本补丁的锅，但用户/ reviewer 会拿它当反例。在 docstring 或 PR 的 “Limitations” 里写清楚：

> IPv6 CIDR entries (e.g. `fe80::/10`) still crash httpx and are not handled here; that is tracked upstream in httpx #3221 / PR #3741. This change only covers bracketed literals.

另外两类边界也建议在 docstring 里点一句，避免 reviewer 拿它们当反例：

- `no_proxy="[:]"`：sanitizer 按“malformed 不改”返回，重试还是同一个值，**仍然 crash**（`InvalidURL: Invalid port: ']'`）。补丁的承诺应限定为“合法的括号 IPv6 字面量”。
- `no_proxy="[localhost]"`：httpx 本来就不崩，补丁不改它；它生成 `all://*[localhost]`，和真实 host `localhost` 不会匹配，属于“静默无效”。这不是本补丁引入的，但说明“带括号就 work”并不成立。
- `no_proxy="[fe80::]/10"`：regex 会匹配成 `address=fe80::, prefix=10`，sanitizer 丢掉 `/10` 后返回 `fe80::`，于是“一个 /10 子网”被收窄成“单个主机”。这是 lossy；既然 scope 只承诺括号字面量，就在文档里写明“prefix 会被丢弃”。

---

## 5. 中低优先级（可改可不改，但建议 PR 前顺手处理）

| # | 位置 | 问题 | 建议 |
|---|---|---|---|
| M1 | `test_no_proxy_ipv6.py:92`、`:129`、`:61`/`:85` | 测试依赖 httpx 私有 `_http._mounts` 和 SDK 私有 `_async_client` | 可接受（没有公开 API 能断言 mount）；在测试里加一句注释说明“private on purpose”，避免 reviewer 以为是疏忽 |
| M2 | 测试 `:161` | `thread.join(timeout=30)` 后没有 `is_alive()` 检查，线程卡死时测试会“假通过”（只要 errors 为空） | `join` 后加 `assert not thread.is_alive()`，或收集 `is_alive` 结果断言 |
| M3 | `client.py:207-221` | `[127.0.0.1]` / `[localhost]` 不会被清洗，也不 crash，但 httpx 生成的 mount 是 `all://*[127.0.0.1]` / `all://*[localhost]`，和真实 host 不匹配 → 括号形式的 IPv4 / localhost **静默失效** | 不在本补丁 scope（只承诺 IPv6），但可以在 docstring 里一句话说明“bracketed IPv4/localhost 不在本补丁内”，避免“为什么只处理 IPv6”的追问 |
| M4 | `client.py:508-517` | env 被临时改写时没有任何 debug/warning 日志，线上很难排查“为什么初始化慢了一拍” | 可选：`logger.debug("sanitized no_proxy for client construction")`，注意不要打印 env 值（可能含敏感 host） |
| M5 | commit 作者 | `liyihang866 <33625453+liyihang866@users.noreply.github.com>` | **不是缺陷（已核验）**：上游大量 commit 使用 `users.noreply.github.com`，仓库没有 DCO/sign-off 要求，未签名提交也普遍；保持现状即可。你 playbook 里的 `liyihang <15690858998@163.com>` 是 WeKnora 的约定，OpenViking 不要求统一 |
| M6 | Windows env 大小写 | `no_proxy` / `NO_PROXY` 在 Windows 是同一个变量，`originals` 可能记录两次 | 实测还原无碍（第二次读到的已是 cleaned 值，不会重复记录）；不需要改，最多在注释里说明“Windows 上两者等价，还原仍正确” |
| M7 | 测试并发用例 | `except BaseException` 收集异常（已加 `# noqa: BLE001`） | 可接受；但 `SystemExit`/`KeyboardInterrupt` 也会被吞进 `errors`，测试里无所谓 |

---

## 6. 做得好的地方（PR 里可以主动讲）

1. **没有用 `trust_env=False`**：这是 #2121 被拒的方案，你避开了，保住了代理和 CA 环境。这是这个补丁最重要的设计正确性。
2. **用 `ipaddress` 校验而不是纯正则**：`[localhost]`、`[:]` 不会被误改；这比“看到括号就剥”稳得多。
3. **`finally` 还原 + 异常路径测试**（L44–50）：环境变量污染是这类 workaround 最容易翻车的地方，你专门测了。
4. **锁 + 并发用例**：意识到进程级 env 的竞态，并写了 8 线程测试，虽然锁的范围有限（见 H2），但方向是对的。
5. **async/sync 双路径都测**：`SyncHTTPClient` 只是包 `AsyncHTTPClient`，但很多人会漏测 sync 入口。
6. **回归测试守住了 `trust_env`**：L77–97 断言 `http://` mount 还在，防止未来有人“简化”成 `trust_env=False`。
7. **ruff / Conventional Commits / 测试命名**：符合仓库规范，CI 的 lint 面没有额外风险。

---

## 7. 具体修改清单（按顺序）

1. **B1**：`_sanitize_no_proxy_entry` 里先 `split("%", 1)[0]` 再校验；更新测试 L29、L133；加 zone 说明注释。
2. **B3**：改写 `client.py` L190–194 注释与 commit message（去掉 “no per-port matching”，写清“丢端口 = 扩大绕过范围”）。
3. **H1**：`except` 里先判断 env 是否真的含 `[`，否则 `raise`（或改成预检式构造）；补一个“干净 env + 非法 base_url 不进入重试”的测试。
4. **H2**：删掉/限定“线程安全、不会看到半还原 env”的 claim；如果保留锁，写真正并发（独立 loop）的测试，或至少承认现有测试只覆盖“多线程提交到同一 worker loop”。
5. **H4/H5**：docstring 版本表述、CIDR 限制说明，以及 malformed / `[localhost]` / bracket+prefix 的边界说明。
6. **B2**：把 scope 收窄成“括号字面量”，PR/issue 都不碰 #2113 的 CIDR 和 embedder 结论。
7. **M2**：并发测试补 `is_alive` 断言（如果保留）。
8. 本地跑齐：3.8 / 3.9 / 3.10 / 3.12 的 CI 同款命令；py3.12 全量套件；`ruff check` + `ruff format --check`。
9. `git fetch origin && git rebase origin/main`（`client.py` 未变，应该无冲突）。
10. 开 issue（§9），等 owner 回复。
11. 开 PR（§10），`Related Issue` 链接，Human Involvement 如实勾选。

---

## 8. PR 前 checklist

- [ ] 3.8 CI 本地全绿（不是“我只跑了 3.12”）
- [ ] 干净 env + 非法 `base_url` 不会进入重试（否则就是白改 env）
- [ ] “并发安全”的 claim 有真实并发测试支撑，或已从注释/PR 里删掉
- [ ] malformed（`[:]`）、`[localhost]`、bracket+prefix 的边界已在 docstring 写清
- [ ] `no_proxy` 含括号时 initialize 成功；不含括号时行为与 main 完全一致
- [ ] `http_proxy` / `https_proxy` 仍然生效（L77–97 测试守住）
- [ ] 失败路径 env 还原（L44–50 测试守住）
- [ ] `[::1]:8080` 的语义扩大在注释/PR 里写明
- [ ] 不再声称修 #2113；CIDR 写成 known limitation
- [ ] commit message 里没有 “no per-port matching”
- [ ] issue 已开且 owner 已表态
- [ ] PR diff 只含 `client.py` + 测试；没有顺手格式化别的文件
- [ ] PR 模板：Description / Human Involvement / Related Issue / Type=bugfix / Testing 填全
- [ ] 能不看稿解释：为什么 trust_env 不能关、为什么锁、为什么必须还原 env、为什么 3.8 要剥 zone

---

## 9. Issue 草稿（可直接改用）

> 最新可粘贴版见 `issue-draft.md`（已去掉本节的嵌套围栏和多余参数）。

**Title**: `[Bug]: Python SDK fails to initialize when NO_PROXY contains bracketed IPv6 literals`

**Body**:

````markdown
### Describe the bug

`AsyncHTTPClient.initialize()` raises `httpx.InvalidURL` when `no_proxy` / `NO_PROXY`
contains a bracketed IPv6 literal such as `[::1]`. The SDK never gets a usable
HTTP client, even though the OpenViking server itself is reachable.

### Environment

- openviking-sdk: main (also reproduced on a local branch with a bracket-stripping patch)
- httpx: 0.25.2, 0.27.0, 0.28.1 (all affected)
- Python: 3.8, 3.9, 3.10, 3.12
- OS: macOS / Linux

### To reproduce

```bash
NO_PROXY='[::1]' python - <<'PY'
import asyncio
from openviking_sdk import AsyncHTTPClient

async def main():
    client = AsyncHTTPClient(url="http://127.0.0.1:1933")
    await client.initialize()
    await client.close()

asyncio.run(main())
PY
```

Result:

```
httpx.InvalidURL: Invalid port: ':1]'
```

The same happens for `[::1]:8080`, `[::1]/128` and `[fe80::1%eth0]`.

### Root cause

httpx reads `no_proxy` when `trust_env=True`. For `[::1]`, `is_ipv6_hostname()`
does not recognize the bracketed form, so httpx builds the pattern
`all://*[::1]`, and `URLPattern` fails to parse it. This is an httpx parsing
issue, but it makes the SDK unusable because a process-wide environment
variable set by unrelated software is enough to break client construction.

### Why bracketed literals appear in practice

Bracketed IPv6 is not the curl-standard form (curl says "should then be given
without enclosing brackets"), but Node/undici-based tooling compares against
WHATWG `URL.hostname`, which keeps the brackets, so some desktop apps append
`[::1]` to the machine-wide `NO_PROXY` for every child process. See the
discussion in https://github.com/encode/httpx/pull/3741 (comment from
2026-10-24). Users cannot always remove that entry.

### Expected behavior

`initialize()` should not crash on a bracketed IPv6 literal. Two acceptable
options:

1. Tolerate the form while constructing the client: temporarily strip the
   brackets (and restore the environment afterwards), keeping `trust_env=True`
   so proxies and CA settings still work. Port/prefix cannot be represented by
   httpx for an IPv6 literal, so they would be dropped; that widens the bypass
   from one port to all ports of the address, which seems acceptable because the
   alternative today is a hard failure.
2. Fail fast with an actionable error that names the offending entry, instead
   of surfacing a raw `httpx.InvalidURL`.

### Scope / non-goals

This issue is only about bracketed literals. Bare IPv6 CIDR entries such as
`fe80::/10` still crash httpx and are tracked upstream in
https://github.com/encode/httpx/issues/3221 (and the unmerged PR #3741); this
issue does not propose changing CIDR semantics.

### Additional context

`trust_env=False` is not a fix here: it would bypass proxy/CA configuration for
everyone. The SDK should keep honoring the environment.

Note: the traceback in issue #2113 is in the embedder path
(`openviking/models/embedder/volcengine_embedders.py` →
`volcenginesdkarkruntime`), not in `sdk/python`'s `AsyncHTTPClient`. This issue
is scoped to client construction in the Python SDK; it does not claim to fix
the embedder/Ark SDK path or the bare-CIDR behavior discussed in #2113.
````

> 说明：Issue Origin 如实选 “Observed or reproduced in a real environment”（你确实用上面的脚本复现了）；不要选 “Inferred by AI”。如果维护者问“真实用户场景是什么”，把 httpx PR #3741 那条 undici 的评论贴过去，并说明你是从该讨论发现括号来源的。

---

## 10. PR 描述草稿（等 issue 通过后再用）

> 最新数字（24 用例 / 230 测试 / clean commit）见 `pr-draft.md`。

**Title**: `fix(sdk): tolerate bracketed IPv6 literals in NO_PROXY`

```markdown
### Description

`AsyncHTTPClient.initialize()` currently raises `httpx.InvalidURL` when
`no_proxy` / `NO_PROXY` contains a bracketed IPv6 literal (`[::1]`,
`[::1]:8080`, `[fe80::1%eth0]`). Bracketed values are written machine-wide by
some Node/undici-based desktop apps, so this can brick the SDK even though the
server is reachable.

This change keeps `trust_env=True` and, only when construction fails with
`InvalidURL`, retries once with the brackets removed from `no_proxy` /
`NO_PROXY`; the original environment is restored in a `finally` block, and the
retry is serialized with a lock.

### Behavior

- `[::1]` → bare `::1` while the client is built; env restored afterwards.
- `[::1]:8080` → `::1`: the port cannot be represented in an IPv6 no_proxy
  mount, so the bypass widens from one port to all ports of that address. This
  only affects environments that previously crashed.
- `[::1]/128` → `::1`: the prefix is dropped (httpx has no IPv6 CIDR mounts).
- `[localhost]`, `[:]`, bare IPv6, IPv4 and hostnames are left untouched
  (`[:]` is malformed and will still raise; this change only promises valid
  bracketed IPv6 literals).
- IPv6 CIDR (`fe80::/10`) is **not** handled; it still fails and is tracked in
  httpx #3221 / PR #3741.

### Testing

- Added `sdk/python/tests/test_no_proxy_ipv6.py` (6 test functions, 23 cases):
  sanitizer table, restore-on-error, async + sync initialize, proxy-still-honored
  regression, NO_PROXY-only / multi-entry / port variants, 8-thread concurrency.
- CI matrix (3.8, 3.9, 3.10, 3.12) passes locally; full `sdk/python/tests` suite
  (229 tests) passes on 3.12; `ruff check` and `ruff format --check` pass.
- Manual check against httpx 0.25.2 / 0.27.0 / 0.28.1.

### Related Issue

Closes #<issue-number>

### Human Involvement

- [x] A human participated in the implementation or review loop
```

> Human Involvement 按真实情况勾；不要勾 “generated entirely by AI agents” 之外的错误选项。勾之前确认你确实能解释每一行——PR 被问到时答不上来，比代码有 bug 更伤。

---

## 11. 如果维护者说“不该改代理语义”——Plan B

不要硬推。退到一个**不改变任何语义**的最小补丁：

- 捕获 `httpx.InvalidURL`，检查 `no_proxy`/`NO_PROXY` 是否含 `[`；
- 若含，抛出 `ValueError`，message 直接告诉用户：`NO_PROXY contains bracketed IPv6 literals (e.g. [::1]); httpx cannot parse them. Use the bare form (::1) or remove the entry.`；
- 不改 env、不重试、不碰 `trust_env`。

这个版本约 20 行 + 2 个测试，几乎不可能被以“改语义”为由拒绝；缺点是用户仍要自己改环境变量。但它至少把“莫名其妙的 InvalidURL”变成“知道该改什么”，对 SDK 也是净收益。如果 issue 讨论的结论是“OpenViking 不该做兼容”，这就是可交付的替代品。

---

## 12. 总体评价

| 维度 | 评价 |
|---|---|
| 问题定位 | 准确，触发链和 httpx 源码对得上 |
| 设计取舍 | 正确避开 `trust_env=False`；用 ipaddress 校验；env 还原；锁 |
| 测试 | 覆盖好（23 例，async/sync/并发/失败还原），但依赖私有 `_mounts` |
| 测试真实性 | **8 线程用例没有真正并发**（全在 `run_async` 的同一个 worker loop 上）；删掉锁测试仍过，锁的声明没有证据 |
| 兼容性 | **3.8 红**，必须修 |
| 事实表述 | **per-port 注释错误**，commit body 同错；#3221 引用不准确 |
| scope | 与 #2113 不符；必须收窄成“括号字面量”，并把 CIDR 写成 known limitation |
| 流程 | 缺 issue；SDK 语义变更必须先过 owner |
| 规模 | 238 行 > 200 优先线，可压但非硬伤 |

一句话：**这是一份“有真实场景、工程上认真、但叙事和兼容性没对齐上游”的补丁。** 代码不用重写；把 3.8、注释、scope 三件事修掉，再走 issue → owner → PR 的流程，过 review 的概率会高很多。

---

## 13. 本地修复结果（2026-11-10 更新）

按 §7 在本地做了可 PR 版本，未 push、未动远端：

- 新分支 `review-fix-clean`（base upstream main `cd079c74`），单 commit `d9aa27bd` `fix(sdk): handle bracketed IPv6 no_proxy entries`，2 files changed，+286/−1。
- 修掉 B1（3.8 统一剥离 zone）、H1（`_has_sanitizable_no_proxy()` 门禁，干净 env / 非法 base_url 不再重试）、B3/H2/H4/H5（注释与测试声明）。
- 验证：3.8 / 3.9 / 3.10 / 3.12 全量各 230 passed；24 个 no_proxy 用例四版本通过；ruff / format / diff-check 干净。
- 产物：`review-fix-clean.diff`（完整 patch）、`review-fix.diff`（相对原分支增量）、`issue-draft.md`、`pr-draft.md`。
- 范围未变：仍不处理裸 IPv6 CIDR（#2113 原始 env 仍失败），也不改 `trust_env`；需先开 issue。

---

## 附录：复现命令

```bash
# 1) 最小复现（httpx 直接崩）
NO_PROXY='[::1]' /tmp/ov-venv/bin/python - <<'PY'
import httpx
httpx.AsyncClient()
PY

# 2) 本分支复现（#2113 的 env 仍然失败）
/tmp/ov-venv/bin/python /tmp/repro_2113.py

# 3) 3.8 CI 同款
cd sdk/python && /tmp/ov38/bin/python -m pytest tests/test_no_proxy_ipv6.py -q -o addopts=''

# 4) 全量 + lint
/tmp/ov-venv/bin/python -m pytest sdk/python/tests -q -o addopts=''
/tmp/ov-venv/bin/ruff check sdk/python/openviking_sdk/client.py sdk/python/tests/test_no_proxy_ipv6.py
/tmp/ov-venv/bin/ruff format --check sdk/python/openviking_sdk/client.py sdk/python/tests/test_no_proxy_ipv6.py
```