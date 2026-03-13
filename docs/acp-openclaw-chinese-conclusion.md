# ACP / OpenClaw / Sessions 中文结论

## 1. 官方 ACP 文档真正稳定的核心是什么

基于 Agent Client Protocol 官方文档，目前最稳定、最明确的核心是：

- 协议基于 JSON-RPC 2.0
- 核心交互是会话模型：
  - `initialize`
  - `authenticate`（如需要）
  - `session/new`
  - `session/load`
  - `session/prompt`
  - `session/cancel`
- 当前最成熟的 transport 是 **stdio**
- **Streamable HTTP 仍在 draft proposal in progress**

这意味着 ACP 官方当前更偏向：

- IDE / Client 与 Agent runtime 的对话协议
- 交互式 session 协议

而不是完整的后端 orchestration REST API。

---

## 2. ACP 官方更像什么

ACP 更像：

```text
IDE / Client
   <-> ACP session protocol
Agent runtime
```

不太像：

```text
Planner / Dispatcher / Task Orchestrator
   <-> Full runtime control plane API
Gateway / Worker pool / Channel bindings
```

所以如果 controller 需要：

- durable task truth
- worker session registry
- thread bindings
- run status recovery
- artifact verification
- replan / retry / repair loop

那这些并不是 ACP 官方最核心、最成熟直接提供的内容。

---

## 3. OpenClaw 里已经验证能用的能力是什么

在 OpenClaw 的 tool/runtime 层面，已经验证这些能力存在并可用：

- `sessions_spawn(runtime="acp")`
- `sessions_send`
- `sessions_list`
- `sessions_history`
- Discord thread-bound ACP session
- thread follow-up
- thread result delivery

也就是说：

## ACP session 能力在 OpenClaw 内部 runtime/tool 层是存在的。

---

## 4. 当前真正卡住的点是什么

卡住的不是 ACP，也不是 Discord/Codex。

真正卡住的是：

## 外部 controller 调 OpenClaw Gateway 的 HTTP API 契约不匹配

当前已经联调确认：

- `/v1/responses` 可用
- `/v1/sessions/spawn` 当前 404
- controller 不能假设 Gateway 已公开完整 `sessions/*` HTTP API

所以现状是：

- **内部 tool/runtime 层可以做 session orchestration**
- **外部 HTTP controller 不能直接依赖同名 REST endpoint**

---

## 5. 这意味着 controller 的正确策略是什么

短期正确策略：

## controller 不直接依赖不存在的 `/v1/sessions/*` HTTP API

而是：

- controller 调 `/v1/responses`
- 由 OpenClaw 主 agent 在内部使用 tool/runtime 能力完成：
  - spawn ACP session
  - send follow-up
  - read thread
  - summarize / verify results

即：

```text
controller
  -> /v1/responses
  -> OpenClaw main agent
  -> internal tools/runtime
  -> ACP / Discord thread / worker session
```

---

## 6. 长期正确策略是什么

长期应该把 OpenClaw 运行时能力抽象成稳定控制面，而不是让 controller 永远依赖 prompt 间接编排。

理想状态是存在：

- worker/session create
- session send
- run status
- thread read / event read
- cancel / resume

无论最终由：

- OpenClaw 官方公开 HTTP API
- 你自己封装 Runtime API
- 或未来 ACP remote transport 成熟

controller 都应该面向 **RuntimeAdapter 抽象**，而不是绑死某一个当前实现。

---

## 7. 最终建议

### 不推荐
- controller 直接把 ACP 当成自己的主控制协议
- controller 直接依赖当前不存在的 `/v1/sessions/*` HTTP API

### 推荐
- 现在：controller 经由 `/v1/responses` 间接编排 OpenClaw
- 代码层：引入 `RuntimeAdapter`
- 未来：再补 `FutureSessionsAdapter` / `FutureACPAdapter`

这样既能：

- 先打通当前 OpenClaw
- 又不会把 controller 架构绑死
