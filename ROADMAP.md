# ROADMAP

記錄未來規劃、待辦、研究及暫緩事項，不代表已承諾時程。隨開發進程即時滾動更新，主動淘汰已完成、失效或被取代的事項；歷史由 Git 保存。開始實作時標記已啟動，當前進度與交接以 [NOTE.md](NOTE.md) 為準。維護方式見 [Development workflow](docs/development-workflow.md)。

## Planned

### Message-driven multiplexed STDIO（已啟動）

- [ ] M0–M5: baseline, persistent reader/router, lifecycle isolation, local notifications, opt-in integration and real acceptance. See [design and acceptance gates](docs/message-driven-stdio-design.md). M0/M1/M3/M4 locally accepted; M2 conditionally accepted; M5.1 scoped and general lifecycle logging Linux ARM64 local acceptance complete; see NOTE.md. Retain serialized default.
- [ ] M6: coordinate Terminal Toolkit unsolicited execution notifications after receiver acceptance; local only, no hosted dispatch.

### Codex Status startup isolation（已啟動）

- [x] CS6 (CS1–CS6 scoped locally accepted via split regression): [startup isolation design](docs/codex-status-startup-isolation.md). Separate baseline defect; M5.4d scoped local acceptance complete; Linux ARM64 split acceptance complete; remaining platform and production gates remain.

## Backlog

- **Codex status capability probe isolation (CP1–CP6; independent, non-blocking development)**: [design and acceptance matrix](docs/codex-capability-probe-isolation.md). Develop on `feature/codex-capability-probe`; design complete, implementation not started. Not a prerequisite for M5/M6 development or scoped acceptance. Existing production safety gates remain unchanged.

- **mTLS certificate automation**: operator tooling for certificate issuance and rotation.
- **Control-plane allowlisting**: evaluate IP-based controls or tighter network restrictions.

## Research

- **Readiness**: assess remaining gaps against the existing [health and readiness model](docs/health.md); do not duplicate implemented connectivity and startup checks.
- **Tracing**: assess remaining end-to-end OpenTelemetry span coverage across poll, MCP and response; existing trace-context propagation is documented in [configuration](docs/configuration.md).

## Deferred

- **MCP reverse communication / progress forwarding**: revisit when ChatGPT / Control Plane support and feedback are clearer. Validate server-initiated notifications and requests (e.g. sampling) separately; evaluate queue integration and session lifecycle only after delivery is demonstrated. See [MCP experiments](docs/mcp-experiments.md).

- Message-driven STDIO: M4 local integration accepted; M5 local full repository race passed (cache reused); hosted multi-conversation acceptance pending. Serialized remains default. Before production opt-in, restore external cancellation only with a trusted upstream target-incarnation contract (M5.2 fail-closed locally accepted; hosted ACK interpretation pending), legacy multi-session negotiation (M5.3 deferred), M5.4 residual resource and hosted preservation gates (M5.4a eager installation separation locally accepted; M5.4b owner-context contract locally accepted; M5.4c combined lifecycle fault injection locally accepted; M5.4d split uncached regression locally accepted on macOS and Linux ARM64), and hosted/cross-platform acceptance of general child lifecycle logging (Linux ARM64 locally accepted including E2E compatibility). M6 remains dependent on M5.
