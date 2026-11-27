# OpenViking dogfooding — 2026-11-11

## 环境

- macOS 26.7.1 arm64，uv 0.12.9
- 安装：`uv tool install --python 3.12 "openviking[local-embed]"`
- 版本：openviking-server 0.5.4.1、`ov` 0.5.4.1、Python 3.12.12
- embedding：local / `bge-small-zh-v1.5-f16` / 512 维
- VLM：`openai-codex` / `gpt-5.6-terra`（ChatGPT 登录）
- server：`127.0.0.1:1933`，workspace `~/.openviking/data`

## 真实使用路径

1. `openviking-server init` 生成 `~/.openviking/ov.conf`
2. `uv tool install` 本地编译 `llama-cpp-python 0.3.36`，约 16 分钟
3. `ov config add custom --name local --url http://127.0.0.1:1933 --activate`
4. `ov add-resource docs/en/getting-started --to viking://resources/ov-getting-started-v2 --wait`
5. `ov find` / `ov grep` / `ov tree` / `ov read`

## 发现

### F1. 本地安装耗时且无预编译提示（中）

- `openviking[local-embed]` 从 sdist 编译 `llama-cpp-python`，约 16 分钟；首次 `uv tool install` 看起来像卡住。
- 这不是产品逻辑 bug，但会显著提高首次体验成本。
- 相关：本地 GGUF 并发崩溃已有 #5528（closed）；安装文档未见明确“会编译 llama-cpp”的耗时提示。

### F2. VLM 失败被吞掉，导入显示成功（高）

- 导入 `review-no-proxy-ipv6.md` 时 Codex 返回 429 `usage_limit_reached`。
- 结果：`add-resource` status=success、`errors []`、`queue_status.Semantic.error_count=0`；所有 `.overview.md` 仍是 `[Directory overview is not generated]`；`ov find` 把占位 overview 当结果返回（score ~0.8），`-L 2` 直接 0 结果。
- 代码：`openviking/storage/queuefs/semantic_processor.py:1826` `_single_generate_overview` 捕获所有异常后返回占位字符串（L1863），不向上传播、不记 queue error、不 requeue。
- 已知：#3151（open，2026-07-11）、#5032（open，2026-09-15，label kernel）；#3191 是已获 maintainer approve 但未合并的修复 PR。
- 结论：**已有 issue + 已批准 PR，不是可重复贡献点。**

### F3. Codex VLM 配额与可观测性（中）

- Codex free plan 在 305K tokens 后 429，`resets_at` 约 28 天后。
- `openviking-server doctor` 能正确检测 VLM 配置，但导入路径不会把“VLM 运行失败”映射到任务状态。
- 同上，归入 #5032。

### F4. 首次启动 `ov status` 超时（中低）

- 首次启动/模型加载期间 `ov status` 60s 超时：`请求超时 服务器未在配置的超时时间内响应`；`ov health` 随后正常。
- 属于启动期可用性/CLI 超时体验问题；未找到完全对应的 issue，但与 #6949（CLI poll task status）方向接近。

### F5. `vikingbot` 无 `[bot]` extra 时裸 ModuleNotFoundError（低，已跟踪）

- `uv tool install openviking` 不带 extra，也会安装 `vikingbot` 入口；执行直接 `ModuleNotFoundError: No module named 'prompt_toolkit'`，无安装提示。
- 已跟踪：#5461（open，评论中有人表示要修，存在竞争）。

### F6. telemetry `queue_wait` 大于 total（低）

- 第一次导入 `queue_wait.duration_ms=512396`，`duration_ms=24949`；第二次 521467 vs 415053。
- 代码用 `time.time() - msg.queue_enqueued_at`，消息排队时间可能早于本次 operation 起点。
- 相关：#5792（open，任务完成时刻字段缺失），但不是同一问题；建议只作为观测性小修，不进主押注。

## 候选四问

### A. 让 overview 失败可见/可重试

- 谁需要？所有 VLM 不可达、配额耗尽、超时的用户；真实且常见。
- 该谁修？OpenViking semantic processor / queue accounting，项目内可修。
- 维护者要背什么？错误传播语义、是否 fail 整个导入、重试与 circuit breaker 的统一；已有批准方案 #3191，维护成本已由 maintainer 设计。
- 窗口？#3151/#5032 open，#3191 已 approve；窗口已被占。
- 结论：**不做**。可作为 issue 证据补充，但不是新贡献。

### B. `ov status` 首启超时

- 谁需要？首次安装用户；有真实摩擦。
- 该谁修？CLI/server readiness，项目内。
- 维护者要背什么？启动期语义、超时配置、与 `/ready` 的一致性；中等。
- 窗口？未找到完全重复；但可能被 #6949 类工作覆盖。
- 结论：**低成本 issue 探针候选**；先问 maintainer 是否接受“启动期 status 快速失败/提示初始化中”。

### C. GitHub 现有 issue 扫一遍

- 近期 bug issue 竞争激烈：#6505→PR #6508、#6127→PR #6151、#7014→PR #7015、#6130→PR #6143。
- 多数 issue 是 AI 生成、带最小复现；留给外部贡献者的空间主要是复杂/跨模块问题。
- 结论：OpenViking 作为“主押注”仍不符合打分卡；继续 dogfooding 可以，但不应再投入大补丁。

## 下一步（周期化）

- 每周一次 30–60 分钟：
  1. 扫 OpenViking 新 issue/PR（只看 owner 回复、无 PR、非 AI 批量提交的）；
  2. 真实使用 1 个新场景（memory/session/CLI/导入），记录 2–3 个摩擦；
  3. 每条按四问过滤，只有 owner 明确表态才写代码。
- 若继续本地 VLM：优先 Ollama + 小视觉模型，避免 Codex 配额；
- 否则保持 embedding-only，用 `grep/read/tree` 做轻量回归。