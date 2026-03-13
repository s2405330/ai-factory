# RuntimeAdapter 生产设计

## 目标

让 `ai-factory/controller` 不被当前 OpenClaw 能力边界绑死。

要求同时满足：

1. **现在就能落地**：当前 OpenClaw 仅稳定暴露 `/v1/responses` 时也能工作
2. **未来可升级**：如果以后 OpenClaw 暴露正式 `sessions/*` HTTP API，controller 不需要大改
3. **长期可替换**：如果以后 ACP remote transport 足够成熟，也能增加 ACP-native 适配器

---

## 设计原则

controller 不直接绑定某个具体 transport / runtime API，而是面向统一抽象：

- `dispatch_task(task)`
- 未来可继续扩展：
  - `ensure_worker(...)`
  - `send_followup(...)`
  - `read_results(...)`
  - `cancel(...)`
  - `get_status(...)`

当前阶段先以 `dispatch_task` 为核心落地点。

---

## Adapter 划分

### 1. `ResponsesAdapter`
当前默认生产适配器。

职责：
- 只调用当前已验证可用的 `/v1/responses`
- 让 OpenClaw 主 agent 在内部使用 tool/runtime 能力完成：
  - session spawn / reuse
  - follow-up send
  - thread result recovery

特点：
- 现在就能用
- 是“间接编排”
- 对 controller 最稳

### 2. `FutureSessionsAdapter`
保留位。

适用前提：
- OpenClaw 对外公开稳定的 session/message orchestration HTTP API

目标：
- controller 直接创建 worker session
- controller 直接发送 follow-up
- controller 直接读取 thread/run events

### 3. `FutureACPAdapter`
保留位。

适用前提：
- ACP remote transport 和 runtime-control 语义成熟到足以承担控制面职责

目标：
- controller 直接 speaking ACP / ACP-compatible runtime surface

---

## 当前推荐默认值

```text
RUNTIME_ADAPTER=responses
```

原因：
- 当前 OpenClaw 能稳定公开的 HTTP 路径是 `/v1/responses`
- `/v1/sessions/spawn` 在现网验证中为 404
- 因此 controller 当前最稳路径是经由 responses 间接编排

---

## 当前调用链

```text
controller
  -> ResponsesAdapter
  -> POST /v1/responses
  -> OpenClaw main agent
  -> internal tools/runtime
  -> ACP session / Discord thread / Codex
```

---

## 未来调用链（目标态）

### FutureSessionsAdapter

```text
controller
  -> SessionsAdapter
  -> create session / send / read thread / read events
  -> OpenClaw runtime gateway
  -> ACP session / Discord thread / Codex
```

### FutureACPAdapter

```text
controller
  -> ACP Adapter
  -> ACP transport/runtime control
  -> coding agent runtime
```

---

## 为什么这个抽象对 ai-factory 有价值

你的 controller 真正关心的是：

- task 被成功 dispatch 了吗
- execution 有结果吗
- result 是成功还是失败
- 是否需要 retry / replan

它不应该关心底层具体是：
- responses
- sessions API
- ACP remote
- future run/event API

这些都应该藏在 Adapter 背后。

---

## 当前落地建议

### 第一阶段
- 默认只启用 `ResponsesAdapter`
- 让 controller 可运行
- 把任务 dispatch/结果写回先打通

### 第二阶段
- 若 OpenClaw 暴露稳定 sessions API，再接入 `FutureSessionsAdapter`
- 将长期 worker session / thread registry 真正下沉到 adapter 中

### 第三阶段
- 若 ACP remote transport 成熟，再评估是否需要 `FutureACPAdapter`

---

## 实践结论

当前生产上最合理的策略是：

- controller 面向 `RuntimeAdapter`
- 当前实现使用 `ResponsesAdapter`
- sessions / ACP / thread binding 的复杂度暂时留在 OpenClaw 内部 runtime

这样既能打通当前系统，也不会锁死未来演进方向。
