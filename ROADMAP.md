# ROADMAP

記錄未來規劃、待辦、研究及暫緩事項，不代表已承諾時程。隨開發進程即時滾動更新，主動淘汰已完成、失效或被取代的事項；歷史由 Git 保存。開始實作時標記已啟動，當前進度與交接以 [NOTE.md](NOTE.md) 為準。維護方式見 [Development workflow](docs/development-workflow.md)。

## Planned

### US — Upstream synchronization (local verification complete 2026-12-28)
- [x] US0 Revalidate clean master, upstream tip and merge base; review [integration plan](docs/upstream-sync-2026-12-28.md).
- [x] US1 Preserve upstream ancestry; integrate OpenAPI, version, documentation and SBOM contracts.
- [x] US2 Cloudflared listener ownership and Python runfiles portability.
- [x] US3 HTTP/2 poll connection-pool recovery and cancellation.
- [x] US4 HTTP 401 backoff, restart persistence and credential-safe logging.
- [x] US5 Scoped TLS policy, transport wiring, configuration provenance and Doctor.
- [x] US6 STDIO initialization, generation, identity, deadline and forwarding-mode compatibility.
- [x] US7 Build, vet, full regression, race and cross-project E2E; document platform gates and final diff. Production NO-GO until separately authorized.
- [x] Proxy reattach timing review and focused Linux race/real-process tests. Shared Harpoon sessions are isolated; old-generation STDIO connections are fenced. Keep close/connect ordering under observation.
- [ ] Windows native acceptance on exact merge commit `359a234` using MSYS2/Windows, covering session replacement, cancellation, readiness, child ownership and shutdown. GitHub Actions acceptance is skipped; macOS is outside this acceptance gate. Production remains NO-GO.


### Personal Production (Louis approved 2026-12-26 19:20)
- [x] PP-1a native STDIO child credential isolation and Windows/MSYS2 targeted and two-package regression; deployed via exact de63a57; actual credential migration/least-privilege isolation deferred (not verified).
- [ ] PP-1 least-privilege service identity and private profile credential provisioning/rotation; dependency/advisory review.
- [x] PP-2a scoped Windows direct-child pipe shutdown/recovery ordering, tracked cleanup and final pkg/mcpclient regression (deployed in de63a57).
- [ ] PP-2b representative real long/short parallel MCP, reconnect, deadline/cancel/context isolation, applicable service lifecycle.
  - [x] Scoped Windows production stdio Job Object owner suspended-start/tree cleanup integration, descendant pipe and direct reap fixtures; full mcpclient PASS. Linux cross-compile only; exact de63a57 deployed.
  - [x] Representative Windows real service stop/start, exact de63a57/67cc531 running hashes, normal execute/reconnect and true cross-dialogue overlap (3.1415ms short dispatcher response during 18.041s long request). SYSTEM standalone; upstream queue latency remains.
  - [ ] Deferred: least-privilege identity/real credential provisioning, live fault/cancellation/deadline and full context isolation, sustained reliability, Unix native/deferred CI. No false PASS.
- [ ] PP-3 pinned source/lock/artifact, isolated install/upgrade/rollback and practical diagnosis; Personal Production acceptance is closure. Public Release/signing/unused Hosted Control Plane and deferred platforms/remote CI optional, not PASS.
  - [x] Isolated Windows manual exact binary staging/rollback; latest de63a57 Go 1.27.5 build, version/help/synthetic doctor and same-volume atomic File.Replace old/new/old, original SHA restored; 41 evidence hashes verified; actual manual service update separately verified below.
  - [x] Actual Windows manual pinned Tunnel update 050dacf -> de63a57, running SHA and normal MCP verified; exact old SHA backup retained.
  - [ ] Actual service rollback not exercised; product automatic pinned installer and upgrade/rollback remain follow-ons.

### S — Release signing and trust
- [x] S0 盤點完成；依 Louis 最新要求採 GitHub OIDC keyless＋人工核准，不額外管理私鑰：[Release signing and trust policy](docs/release-signing-trust-design.md)。
- [ ] S1 本機 synthetic fixture policy/schema、既有 verifier binding、拒絕錯 identity/digest/subject/unknown/revoked/replayed key；不修改正式預設。
- [ ] S2 核准 fork provenance policy 與 Toolkit release-sidecar 安裝前驗證；正式 CI 待配額回復及核准。
- [ ] S3（OPTIONAL_DEFERRED、非 PASS）獨立離線 release signer/root ceremony 暫不採用；目前只驗 GitHub keyless 信任材料及核准流程。
- [ ] S4 可信 native 產物安裝、升降版／復原，S5 Hosted Control Plane、正式部署/Production gates。

### MCP forwarding mode observability（本機實作與串接驗收通過）

- [x] Tunnel Client 在實體 STDIO initialize 傳遞有效 forwarding mode；Toolkit 依連線保存並支援舊版 request metadata fallback。模式為診斷資訊，不能作為授權依據。
- [x] Windows 本機驗收：Tunnel 真實 STDIO 選擇 default/serialized/multiplexed；Toolkit standard/CodeMode（direct/shared proxy）並行隔離、缺少／未知值及 deadline 單元；兩案實際串接 end-to-end 4/4 PASS（兩種模式 × standard/codemode）。
- [ ] 其餘驗收：真實部署後的長短請求／重連、跨平台及完整 Windows 回歸；不重啟現行服務，未通過項維持 DEFERRED。

### MM — Modern MCP integration（設計階段）

- [ ] MM0 核對上游 Go SDK／self-contained routing／health observation；保留 caller-owned Legacy fallback。
- [ ] MM3 與 Toolkit 確認不依賴 initialize/discover 的 forwarding-mode 診斷契約。
- [ ] MM5 跨專案驗收：Modern 有／無 discovery、Legacy fallback、兩種 STDIO mode、重連／世代重啟、deadline／identity／race；不合成握手、不改 scheduler。
- [ ] MM6–MM7 平台與真實 Client 驗收、opt-in 與回退。主設計見 Terminal Toolkit docs/modern-mcp-design.md；不代表已支援全部 Modern 功能。

### W Windows AMD64 / MSYS2 原生驗收（已啟動）

- [x] W1 原生工具鏈、CLI/Runtime、搜尋與 VFS、Windows build/回歸本機通過。Tunnel native Go 64 test packages PASS／13 no tests／0 FAIL；Toolkit W2 package-bound native npm 278 tests／268 PASS／10 existing SKIP／0 FAIL；先前失敗原始證據保留。見 NOTE。
- [x] W2 本機 Windows AMD64 回歸及三類原生候選：full、runtime、runtime-cloudflared stage、companion pin、license、SPDX 及隔離 smoke 通過；Toolkit package-bound runner 完整回歸 278 tests／268 PASS／10 SKIP／0 FAIL。修正後 source provenance clean release-style capture/verify 亦已本機通過；W3/W4、簽署信任與 Hosted Control Plane 持續驗收；正式 release 仍未驗。
- [x] W3 scoped 本機隔離：Toolkit production stdio 2/2、Tunnel profile init/list/refusal、offline doctor/設定保存與 synthetic preview staging gate 通過。
  - [ ] W3 外部待驗：Windows named-pipe status 尚未實作；原生 WinSW/SCM 需專用測試環境與核准權限，真正 native upgrade/rollback 缺可信舊版產物；DEFERRED 非 PASS，不得動現有正式服務。
- [x] W4 Windows AMD64 scoped LOCAL-GO，證據、缺口與 Git 收尾完成；完整 Production 仍 NO-GO。Louis 2026-12-25 23:54–23:59 明確指定 macOS、Windows ARM64、正式遠端 CI 為 USER_DEFERRED 待辦（未驗收、非 PASS），不阻礙本輪結案或 Production 判定；其餘 Production 門檻維持。macOS 待適合實機；正式 CI／Windows ARM64 待 Louis 確認 GitHub Actions 配額恢復後再驗證，不提前觸發。GitHub 官方標準 hosted runners 已提供 `windows-11-arm`／`windows-11-vs2026-arm`（公開／私人 repo 均列出），待確認 repo runner 可用性、原生 Go/Node/產物架構及適用測試，不能以 x64 模擬宣稱 ARM64 PASS。https://docs.github.com/en/actions/reference/runners/github-hosted-runners獨立正式 signer/trust、Hosted Control Plane 與正式發行仍各自待驗、另行核准。Production NO-GO。

### P13 Productization（本機開發結案，PASS_LOCAL）

- [x] P13.0–P13.7 Linux arm64 本機產品化開發及隔離驗收、封裝／鎖檔演練完成。2026-12-23 已審查、提交並推送 Terminal Toolkit `e68719a`（main）、Tunnel Client `a4ea7ad`（master），遠端 SHA 核對一致。完整結果、證據及限制見 [P13 本機驗收與交付門檻](docs/p13-local-acceptance.md)；原始缺口分析見 [P13.0](docs/p13-productization-gap-analysis.md)。
- **2026-12-24：本機階段結案，回歸既有主線功能開發。** 正式發行、外部平台和完整服務驗收併入下列 Release Readiness，不阻塞與其無關的主線開發；不將待驗收視為 PASS。Production NO-GO。

### MVP Release Readiness（已啟動；承接 P12／P13 外部交付門檻）

- [ ] 正式候選仍未核准。Toolkit 0.7.1-preview.5（source `16659eb6c0c4c41b88593129c98bb998386906a3`）及 Tunnel 0.0.24-preview.3（source `20daec98fee207da3c842d3dece07eb7cf2df874`）本機 build/install/provenance/SHA/離線 smoke PASS；payload SPDX inventory hash 核對 PASS。Toolkit `check-preview-readiness.sh` exit 0 只驗 Preview artifact/provenance，repo 無 release-sidecar verifier。Tunnel unsigned release-shaped client staging 已用候選 binary SHA `8a96ae1937385243dbcad0a59fe04382a2c627a8629e2597e5a805a7f1e3c39a`、source LICENSE/NOTICE/cloudflared manifest、官方 artifact license report builder 及既有 L6 cloudflared pin 建置；cloudflared 2026.10.2/release commit `002a5ccaf75a4e612bfa451063c1d82a2d13336b`/module sum/manifest/hash 相符，但 binary provenance project HEAD 是舊版 `e84eeb7` 且未簽署。官方 client SBOM positive exit 0，隔離 binary mutation negative exit 1（SHA mismatch）；SBOM `/tmp/tunnel-client-0.0.24-preview.3-linux-arm64.spdx.json` SHA `1fbdc1efdf5d66cce93e1c2bed3ca879753328bc30bab5ccd7bf0df5716c8358`。官方 Tunnel `preview_transition_test.py` 的 OLD/NEW/TOOLKIT source 與 PINS 常數仍是 P12 值，但 `select()` 硬編碼 Toolkit `.3/.5`、Tunnel `.1/.3` 標籤，與來源／hash pins 不一致；現有 Tunnel `.2`、Toolkit `.4` hash 符合 PINS["new"]，候選 `.3/.5` 不符。fixture 未執行。既有 pointer-only rehearsal `/tmp/p15-version-transition/result.json` SHA `398acf33c45834c43f45853aa03558ac724e91642b40bf5f57edcfdfc127eb7f` 不代表 service/config migration。正式 archive provenance、signer/trust、CI、其餘平台、外部服務仍 DEFERRED；Production NO-GO。Evidence index `/tmp/p15-local-candidate-evidence.json` SHA `22e53a91d83b234953c1395e96b8717aaeebc797561dd152ee877766d2f78164`.
- [ ] P12.5 遠端 CI：補齊未完成的 Toolkit macOS 與 Tunnel Build binaries 驗收，核對支援平台（含 macOS／Windows 原生）、實際安裝及設定遷移。queued／skipped／deferred 不算 PASS。
- [ ] P12.6／P13 實際產品環境：正式服務管理器、跨程序設定及診斷、GUI、Hosted Control Plane、真實 tunnel、升降版／受保護回退／執行中作業遷移依各自驗收及授權門檻另案進行。
- [ ] 真實發行與部署仍須獨立核准；本機結案不等於正式候選、發行或 Production GO。

- [x] P9 提交及乾淨候選產物建置已由 P12.4 完成；後續發行仍需獨立授權。
- [ ] 🔴 取得限定 Preview 的明確風險決策，或等待 Sandbox / Zod 與通知相依修復。2 High、2 Moderate 尚未解除。
- [ ] 確認 GitHub preview-release 環境保護、既有標籤與草稿流程。P12 歷史版本為 Toolkit 0.7.1-preview.4、Tunnel Client 0.0.24-preview.2；本機候選提案為 Toolkit 0.7.1-preview.5、Tunnel Client 0.0.24-preview.3，尚未建立 tag 或正式發行。
- [ ] 另行授權推送、建立標籤及發行。跨平台原生與正式環境門檻仍待驗收，Production NO-GO。

### 非阻塞式 MCP 產品化（已啟動）

產品化總覽（2026-12-24；兩案共同維護，以下以驗收範圍區分，不以單一百分比估算）：

| 階段 | 內容 | 狀態 |
| --- | --- | --- |
| M0–M5 / L1–L5 | 基礎行為、生命週期、相容性及本機資源邊界驗收 | PASS_LOCAL；部分舊版協商與 SDK/部署資源門檻保留 |
| L6 / L7 | 來源及產物可靠性、各平台建置證據、隔離回復 | 本機分階段驗收；個別離線建置及跨平台、正式回退仍待 |
| M6 / P12 | 本機通知、Preview 及跨對話驗收 | P12 跨對話使用者確認 PASS；P12.5 遠端 CI、Hosted 通知及服務驗收待辦 |
| P13.0–P13.7 | 缺口盤點、安裝、設定遷移、服務生命週期、診斷、升降版、首次使用、產品驗收 | PASS_LOCAL；P13 本機結案並回主線 |
| 主線產品品質 | Skills 分頁、既有診斷、CLI 相容性 | 本機專項 PASS；完整回歸及真實跨平台介面仍待 |
| MVP Release Readiness | 正式候選來源、鎖檔/封裝、SBOM、簽署、CI 與真實產品驗收 | OPEN；正式上線尚未核准，Production NO-GO |

使用文件：[首次使用、非阻塞式狀態判定與修復](docs/p13-first-use.md)。2026-12-24 已補充本機狀態解讀、逾時/取消、不確定結果與診斷遮蔽說明，完整本機回歸入口已執行：Toolkit 261 PASS／2 SKIP／0 FAIL（263 項，exit 0），Tunnel Go 全套及本機 E2E exit 0。Toolkit 兩項 SKIP 的名稱/條件待核對，不計 PASS。

下一步順序：本機完整回歸與使用文件 → 固定候選及產物證據 → 支援平台原生安裝/遷移、CI 與實際產品環境驗收 → 風險審查與獨立發行核准。已通過的 P12/P13 不重複；保留序列化預設、現行權限、隔離及安全邊界。

- [x] 沿用 P12 Preview 跨對話驗收及 P13 本機產品化證據；2026-12-23 使用者確認 P12 測試通過。
- [x] 2026-12-24 03:17：配套 Toolkit 六種 diagnose 狀態、輸出及遮蔽專項 14/14、build、diff check PASS；本次未修改 Tunnel 程式碼。
- [x] 2026-12-24 03:20：Tunnel 自身離線診斷與 CLI 狀態專項 PASS；合成 doctor、health、request 資料驗證錯誤分類、就緒狀態、修復提示及摘要遮蔽；diagnose、health、doctor 相關 Go 測試 exit 0。無可重現缺陷，未修改程式碼。
- [x] 2026-12-24 03:22：`go test ./cmd/client -count=1` 本機 CLI package exit 0（loopback stub 與合成 fixture，CLI／doctor／health／profile／diagnose）；未發現需修正缺陷、未連外部服務。
- [x] 2026-12-24 07:25：Linux ARM64 Go 全套 `go test ./... -count=1` exit 0，77 個回報 package（含本機 E2E、無測試檔項目），exit 0、無失敗；Go 1.27.5，HEAD `8530808`。原報告未列逐項 skip 統計，不宣稱無 skip。診斷/help 核對，無新程式修改。
- [ ] 跨平台及真實服務端到端診斷仍待驗；保持現行權限、隔離與資源限制，本機 fixture 不等於正式環境驗收。
- [ ] 正式候選、跨平台、Hosted Control Plane 與真實服務驗收仍依 Release Readiness 門檻。Production NO-GO。

### Message-driven multiplexed STDIO（已啟動）

- [ ] M0–M5: baseline, persistent reader/router, lifecycle isolation, local notifications, opt-in integration and real acceptance. See [design and acceptance gates](docs/message-driven-stdio-design.md). M0/M1/M3/M4 locally accepted; M2 conditionally accepted; M5.1 scoped and general lifecycle logging Linux ARM64 local acceptance complete; see NOTE.md. Retain serialized default.
- [x] M5.5 Real Runtime Acceptance (scoped Linux ARM64 local acceptance complete; production gates remain): a Fx wiring (local race x3 passed), b startup/initialization/reader ownership (scoped local race x3 passed), c modern concurrent sessions and routing (scoped local race x3 passed), d restart/generation/preservation (scoped local race x3 passed), e fail-closed cancellation/ACK/overload (scoped local race x3 passed), f shutdown and full regression (passed).
- [x] M5.6 Resource Boundary Review: scoped Linux ARM64 local acceptance complete; final full race regression and Windows AMD64/macOS ARM64 cross-compilation passed; platform and hosted production gates remain.
- [x] M5.7 Local Control Plane Compatibility (scoped local): a initial contract audit and matrix recorded; b scoped local isolation and strict negative contract race x3 passed; c scoped local response/error preservation race x3 passed, d scoped local oversized response compatibility race x3 passed, e scoped local notification ACK/progress/warning compatibility race x3 passed, f full local race regression passed; not hosted acceptance.
- [x] M5.8 Production Readiness Review (review only): Go/No-Go matrix and proposed rollout/rollback recorded in design; production NO-GO, gates remain open.
- [ ] M5 follow-up: local hardening accepted; external production gates remain deferred.
  - [x] L1 Real Fx stale-generation callback injection with active pending request (scoped local).
  - [x] L2 Multi-pending physical overflow retirement and replacement recovery (scoped local).
  - [x] L3 Logical overflow recovery with direct generation/router identity and separate E2E same-PID evidence (scoped local).
  - [x] L4 Oversized original ID fallback policy (scoped local; hosted no-response handling remains open).
  - [ ] L5 Aggregate memory budget/stress.
    - [x] L5.1–L5.2 budget foundation and ownership contract.
    - [x] L5.3 logical request admission (scoped local).
    - [x] L5.4 mailbox, notification, initialization cache and history accounting (scoped local).
      - [x] L5.4a response mailbox reservation (scoped local).
      - [x] L5.4b notification and idle queues (scoped local).
      - [x] L5.4c initialization cache (scoped local; specialist and broad Multiplexed race x3 passed).
      - [x] L5.4d history accounting (scoped local; specialist and broad Multiplexed race x3 passed).
      - [x] L5.4e direct router request admission (scoped local; specialist and broad Multiplexed race x3 passed).
      - [x] L5.4f integrated acceptance (scoped local; specialist and broad Multiplexed race x3 passed).
    - [x] L5.5 encoding allocation and transient memory (scoped local acceptance).
      - [x] L5.5a SDK allocation audit and safety contract (scoped local).
      - [x] L5.5b response size preflight and dispatcher fallback (scoped local).
      - [x] L5.5c request/notification rewrite (scoped local; residual transient allocation in L5.5d/e).
      - [x] L5.5d frame/SDK allocation (scoped local; SDK reclamation and aggregate transient limits remain L5.5e/L5.6).
      - [x] L5.5e cache/transient ownership (scoped local; residual SDK allocations and observation/initialize precedence remain L5.6/L5.7).
      - [x] L5.5f integrated acceptance (scoped local; dispatcher release and mailbox precedence fixtures pass).
    - [x] L5.6 deterministic aggregate stress (scoped local) (mixed independent I/O faults, simultaneous cache/mailbox/shim/notification ownership, SDK decoder/batch reclamation, generation churn, observation/initialize precedence and measured transient allocation).
      - [x] L5.6a deterministic harness and accounting/allocation/reclamation baseline (scoped specialist).
      - [x] L5.6b simultaneous cache/mailbox/shim/notification saturation (scoped specialist).
      - [x] L5.6c independent I/O faults and cancellation interleavings (scoped local).
      - [x] L5.6d generation churn and SDK decoder/batch reclamation (scoped physical read boundary; SDK join unavailable).
      - [x] L5.6e transient allocation and observation/initialize precedence. (scoped diagnostic)
      - [x] L5.6f integrated stress acceptance and race x3 (scoped local).
    - [x] L5.7 final acceptance (scoped local; production gates open).
      - [x] L5.7a final contract audit (scoped local; production gates remain open).
        - [x] Guard unsupported child request terminal assignment; deterministic independent write fault interleaving (specialist race x3).
        - [x] Approved four compatibility contracts; router-level characterization race x3.
        - [x] Resolve direct await canceled-at-entry distinction; characterize dispatcher normalization and POST mapping (local recording responder).
        - [x] Verify cache-owner isolation and observation under required initialization admission.
      - [ ] Production gate: SDK decoder join and batch/queue reclamation mitigation or explicit acceptance; physical boundary only locally verified.
      - [x] L5.7b resource safety acceptance (scoped accounting and isolated diagnostics; no RSS/heap cap claim).
      - [ ] Production gate: resource policy for SDK scratch, heap/RSS and deployment limits; diagnostic measurements are not absolute bounds.
      - [x] L5.7c full repository regression and local E2E, Admin UI, native runtime builds and release archive smoke (scoped local; manifests verified).
      - [x] L5.7d review serialized default, experimental opt-in, production gates and residual risks; external hosted/upstream/platform acceptance remains separately authorized.
  - [ ] L6 Release artifact/config provenance.
    - [x] L6.1 Source provenance (scoped local inventory; build closure pending L6.2).
    - [ ] L6.2 Build provenance.
      - [x] L6.2a Toolchain and build metadata (scoped local).
      - [x] L6.2b Dependency closure (selected native inputs; full graph gate pending).
      - [x] L6.2c Admin UI and generated inputs (scoped local; production gates pending).
      - [x] L6.2d Immutable build inputs (scoped local, including .5d crash recovery).
      - [x] L6.2e Final acceptance (scoped local Linux ARM64 runtime).
    - [ ] L6.3 Effective config provenance.
    - [ ] L6.4 Artifact provenance.
    - [ ] L6.5 Verification and negative fixtures.
  - [ ] L7 Isolated rollback rehearsal.
  - [ ] External hosted/upstream/platform acceptance with explicit authorization.
- [x] M5 Local Final Closure: scoped Linux ARM64 acceptance and current full Go/Race evidence reviewed. M5.3 legacy negotiation and external gates remain deferred.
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

L5.7c scoped local full acceptance: execution 360853e6-49ea-4603-8f18-76f81e4d95d1, /tmp/tunnel-l57c-local.5ShvMZjs, exit 0; diff, gofmt, catalog, go build -p 1 ./..., go vet -p 1 ./..., full non-race and race each 5624 pass events including subtests, 8 test skips, 61 passing packages and 8 package skips, independent E2E 600 pass events, no failures, all three test stderr empty. Four previously clean baseline Go files were gofmt-normalized (doctor_command.go, doctor_path_diagnostics_test.go, resolve.go, resolve_test.go); no intended semantic changes. Execution def2571b-0c13-4a8e-9b4a-146b4b630bd1, /tmp/tunnel-l57c-runtime.3m7raYTd, exit 0: frozen-lockfile Admin UI 10 files/50 tests passed, both native Linux arm64 runtime builds and both release archive smoke checks passed including ZIP, checksum and SBOM contracts. Node 22.23.5 differs from pinned 22.23.3; pnpm 12.14.0. Runtime binaries isolated in evidence directory, both hashes verified; archive smoke rebuilds binaries before final hashing. Both 799-entry source manifests verified before this documentation update. No new skips or test timeout increases. Native local scope only, no hosted/platform acceptance or release provenance claim; production NO-GO.

### L5.7d scoped local review disposition

Linux ARM64 local acceptance complete; production NO-GO. Reviewed tracked router, forwarding, generation, notification, history, frame, encoding, dispatcher and runtime changes and remaining tracked E2E/contract test diffs. Earlier specialist reviews cover budget/cache/stress fixtures; untracked inventory reviewed by purpose, not a fresh line-by-line audit of every fixture. Four baseline gofmt changes byte-identical to formatted HEAD. Corrected only the misleading Shim Release test comment; reversing that exact comment change reproduces both tested source hashes. No rerun claimed after comment-only change. L5.7c evidence indexes /tmp/tunnel-l57c-local.latest and /tmp/tunnel-l57c-runtime.latest: all stages exit 0, original 799-entry manifests verified before documentation changes, 796 non-document entries verified before comment correction, both runtime hashes verified. Keep eleven untracked Go implementation/test files as candidate source; exclude root pnpm-lock.yaml from future commit pending explicit cleanup (likely Corepack/PNPM initialization artifact, exact creating command unproven); preserve adminui lockfile. No deletion performed.

Serialized remains default; experimental multiplexed opt-in only. Generation fencing, first published terminal error, cancellation observed at entry, buffered response preservation on retirement, generation-global initialization with owner/params-bound cache, child observation independent of delivery, and unrepresentable original ID no-POST contracts accepted locally. Simultaneous cancellation/response select remains nondeterministic. Retained payload budget 64 MiB is not a heap/RSS cap; SDK scratch, decoder join, batch/queue reclamation, repeated downstream defensive copies and deployment resource policy remain open. Physical pipe reclamation evidence is scoped. History exhaustion seals new cancellation identities; ordinary requests continue. Real hosted ACK/POST, upstream trusted incarnation, other platforms (including Windows Job Object), release provenance and isolated rollback remain gates. Node patch-version mismatch retained. M5.3 deferred; CP1–CP6 independent. No production restart, commit or push.

### L6 acceptance plan (not started)

- L6.1 Source provenance: canonical sorted source manifest with paths and SHA-256, Git HEAD and dirty/untracked disposition; reject missing, changed or unexpected build inputs; distinguish tested snapshot from commit identity.
- L6.2 Build provenance: record Go/Node/PNPM/SDK versions, dependency lock hashes, target OS/arch, CGO and build/link flags, build command and environment allowlist; verify against actual build metadata and reject mismatches. No secrets.
- L6.3 Effective config provenance: record redacted resolved mode and source precedence (defaults/YAML/env/CLI), concurrency and initialization settings; verify serialized default and explicit experimental opt-in, reject unexpected mode or unsafe ambiguity.
- L6.4 Artifact provenance: bind each runtime flavor to source/build/config records, binary SHA-256, archive manifest/checksum and embedded/downloadable SBOM; verify actual archive contents and distinguish rebuilds. No release publication.
- L6.5 Verification: deterministic positive and negative fixtures for modified source, missing input, dirty-state mismatch, toolchain/flags/config mismatch, swapped flavor, altered binary/archive/SBOM and secret redaction; preserve commands, exit codes and manifests; local verification does not substitute for hosted/platform acceptance or L7 rollback.

### L6.1 source inventory hardening (in progress)

Added scripts/source_provenance.py and source_provenance_test.py: deterministic JSON inventory of Git-visible regular files, full HEAD, dirty state, executable bit, tracked classification and explicit untracked exclusions. Reject unmerged index, assume-unchanged/skip-worktree and unsupported index modes, missing files and symlinks. Release mode requires clean Git status; this is not proof of a hermetic build. Double inventory detects ordinary concurrent mutations, not an atomic snapshot or adversarial TOCTOU. Ignored adminui/node_modules and external inputs are outside scope; L6.2 must bind dependencies and actual build inputs. Root pnpm-lock.yaml explicitly excluded for local inventory only, not deleted. Nine specialist tests passed, including CLI mismatch, changed HEAD, index flags, unmerged and between-pass mutation. Existing release workflow unchanged. Production NO-GO. Remaining: strengthen index/content identity and strict release verification, canonical manifest schema validation, and build-input closure integration.

### L6.1 scoped local acceptance

Strict release identity compares HEAD tree and stage-zero index path/mode/blob maps, then independently hashes raw working bytes using Git blob framing and repository object format. Reject dirty release, unsupported index flags/modes, missing files and symlinks. Raw-byte policy intentionally rejects checkout transformations (e.g. CRLF or smudge filters) even if Git status is clean. Canonical JSON verification compares exact bytes against independently reconstructed inventory, rejecting duplicate keys, type coercion, unknown fields, duplicate entries and path aliases. Twelve specialist tests passed including mocked clean status with raw/index mismatch, mode mismatch and canonical negatives. Evidence index /tmp/tunnel-l61-final.latest. Local inventory explicitly excludes root pnpm-lock.yaml; no deletion. Double-pass capture is not atomic, does not defend against adversarial path replacement or ABA, and excludes ignored inputs. Manifest is unsigned and not a trust anchor. L6.2 must bind actual build closure, dependencies and immutable input handling; L6.4 binds artifacts. Existing release workflows unchanged; no production acceptance, commit, push or restart.

### L6.2a scoped local acceptance
Go build identity helper and six specialist tests passed. Native Linux ARM64 full/runtime/runtime-cloudflared builds with explicit offline environment, actual Go 1.27.5 executable, CGO=0, trimpath/buildvcs=false/mod=readonly and linked HEAD/version/flags/flavor passed go version -m and native --version checks. Full CLI exposes only Git SHA in its version output; runtime flavors expose all linked fields. Duplicate metadata path rejected. GOENV=off reports empty effective value. Evidence /tmp/tunnel-l62a-final.latest; source snapshot predates final test-only additions and documentation, not identical to final working tree. Launcher digest is not complete toolchain closure; metadata parser verifies selected fields, not all Go metadata or actual linker invocation independently. No hermetic claim. Production NO-GO.

L6.2b design: enumerate target-specific go list -deps -json and go list -m -json all under the same offline environment; bind module path/version/sums and selected package inputs to source/build records. Reject local replacements or external inputs without explicit inventory; verify cached modules against go.sum and go mod verify, distinguish module cache integrity from immutable build inputs. Include standard library/toolchain and generated/embedded inputs in later closure stages. Test missing module, changed cache, replacement, target-specific dependency mismatch and unexpected input. No network fetching or release workflow changes without separate authorization.

### L6.2b initial selected dependency inventory (in progress)
Offline go list -deps -json succeeded for full/runtime/runtime-cloudflared (541/521/523 packages, 66 external modules each). Full go list -m -json all and go mod verify failed due to missing cached module metadata including mousetrap v1.1.0; no downloads. Added dependency_provenance.py and four passing specialist tests. Selected files hashed, main inputs bound to source inventory, module sums compared to go.sum, replacements rejected. This does not verify module contents against h1 sums, independently authenticate go list output, or prove immutable closure. Evidence /tmp/tunnel-l62b.latest; snapshot predates final test and docs. Remaining: strict path/origin and graph validation, fresh canonical capture/verify, bind build record/platform, selected module cache integrity verification and explicit full-graph blocker. Production NO-GO.

### L6.2b selected module integrity
Reviewed Go dirhash Hash1/HashDir and mod verify. Independently recomputed extracted directory h1 and cached .mod h1 against go.sum for all 66 selected external modules; fresh three-flavor capture/verify passed, six specialist tests passed. Build record digest and GOOS/GOARCH/CGO bound; missing imported package and mismatched module cache path rejected. Evidence /tmp/tunnel-l62b-integrity.latest. Full module graph and go mod verify remain blocked by absent offline metadata; no downloads. Directory and .mod integrity does not verify cached ZIP bytes, full graph, immutable inputs or authenticity of caller-supplied go list/build record. Graph check is missing-edge detection, not complete reachability. Snapshot precedes documentation. Production NO-GO; L6.2b remains open for final hardening.

### L6.2b scoped local acceptance
All three native Linux ARM64 selected package graphs (541/521/523) passed exact package directory/namespace and reachability checks. All 66 selected external modules passed independent extracted directory, cached ZIP and cached .mod h1 verification against go.sum. Eight specialist tests passed including ZIP tamper, illegal entry, unreachable package and cross-module namespace. Fresh capture/verify passed for all flavors and union module integrity. Evidence /tmp/tunnel-l62b-final.latest. Full graph and go mod verify remain blocked by missing offline metadata; no downloads. Strict ZIP policy rejects directory entries, nonregular entries, duplicate names and path aliases; this is a scoped policy, not full Go module ZIP format validation. No adversarial TOCTOU or immutable input claim; source snapshot precedes documentation. Build record/listing authenticity and full toolchain closure remain open. Production NO-GO.

### L6.2c initial Admin UI provenance
Added source-bound staging and canonical three-asset manifest helpers; three specialist tests pass. Fresh stage from 48 source entries excludes existing node_modules/dist; Corepack network disabled, PNPM 12.14.0 offline frozen install from existing /tmp store and Vite build succeeded into isolated assets. Official embedded assets unchanged. Evidence /tmp/tunnel-l62c.latest. Node actual 22.23.5 differs from pinned 22.23.3; PNPM launcher digest not complete toolchain identity. No hermetic network sandbox, store content closure, independent rebuild or Go embed binding yet. Existing production build script unchanged. Production NO-GO; L6.2c remains open.

### L6.2c dependency integrity and repeat build
Independent fresh offline frozen install/build produced all three assets byte-identical to first build and official assets. PNPM store status passed; 3781 content-addressed blobs independently SHA512 checked before/after, PNPM tree 451 entries, installed tree 4290 entries including 319 internal symlinks. Two installation metadata differences only: prunedAt, lastValidatedTimestamp and staging project path; explicit normalization comparison passed. Six specialist tests passed. Evidence /tmp/tunnel-l62c-integrity.latest. Node 22.23.5 versus pinned 22.23.3 explicitly accepted only for diagnostic local run, strict policy rejects mismatch. Store blob hashes do not independently bind package tarball SRI or SQLite index to lockfile; installed tree hashes are snapshot evidence, not independent package authenticity. No OS network sandbox, full Node runtime closure or Go embed binding yet. Production NO-GO.

### L6.2c index and embed diagnostic
Read-only PNPM v11 SQLite package_index: 126 installed package instances bound to lockfile SRI + identity keys and opaque record SHA256. MessagePack record extensions require a compatible decoder; no independent package-file mapping from index yet. 3927 installed regular files match CAS blob contents; 44 unmapped retained for classification. Native esbuild 0.21.5 matches platform package and executable CAS blob. Go list pkg/adminui EmbedFiles exactly three assets, bytes match isolated build; no new binary embed attestation. One specialist index mutation/lock mapping fixture passed. Evidence /tmp/tunnel-l62c-index.latest. PyYAML existing dependency used, no downloads. Full index decoding, generated shim classification and controlled Go build binding pending. Production NO-GO.

### L6.2c decoded index and binary embed
All 126 selected index records decoded using scoped msgpackr inline subset; 3927 indexed files, 3925 direct checks and two scoped transformations (native esbuild and lz-string executable bit). 41 generated shim declared targets resolve to indexed files, virtual lock byte-identical, two state files previously normalized. Four index specialist tests pass. Overlay test binary execution 5de5e4c2-48b6-41f5-b97c-9df2bfc2f3e7 completed exit 0; three embedded hashes match isolated generated assets. Initial inherited GOROOT failure retained; retry used offline allowlist. Evidence /tmp/tunnel-l62c-decoder.latest. Remaining: transformation fallback must not mask invalid original blob, verify actual shim commands rather than marker alone, strict decoder schema and complete file coverage, independent tarball SRI authentication unavailable, Node version mismatch, full runtime closure. Test binary is not release binary. Production NO-GO; L6.2c remains open.

### L6.2c scoped local acceptance
126 selected index records, 3927 indexed files (3925 direct, two scoped transformations), 44 generated files and exact 3971 regular-file coverage passed. Store errors cannot enter InstalledMismatch fallback. 41 shim declared targets and observed exec target/argument patterns checked; not a general shell semantic proof. Six index and six admin specialist tests passed. Prior non-script evidence reverified, isolated embed test rerun with identical three hashes, official assets unchanged. Final evidence /tmp/tunnel-l62c-close.latest (14 hashes). Scoped local closure only: Node 22.23.5 vs pinned 22.23.3, independent tarball SRI authentication, complete decoder schema/general msgpackr support, full mode equivalence, shell semantic proof, full Node runtime closure, OS network sandbox, immutable inputs and release binary binding remain gates. No downloads, production asset overwrite or release actions. Production NO-GO.

### L6.2d initial immutable input primitives
Added explicit UI environment allowlist, independent source copy, strict regular-file inventory rejecting symlink/hardlink and pre/post comparison. Four specialist tests passed. 810 source files staged, 931 inventory entries, source and stage post-verification passed. Native Linux user/mount/network namespace probe and private read-only bind mount write rejection passed. Evidence /tmp/tunnel-l62d.latest. Existing Go allowlist avoids inherited GOROOT; production UI script still inherits environment and follows links. Shared caches and toolchain trees remain mutable; namespace probe is not full build confinement (alternate paths, mount privileges, host writers and ABA remain). UI environment not yet exercised in build. No downloads or production changes. Production NO-GO; L6.2d open.

### L6.2d.2 namespace prototype
Bubblewrap private user/mount/PID/network sandbox, read-only source/toolchain/modules, writable isolated cache/output and tmpfs, explicit Go environment. Background build 644cbfc4-d8ab-4108-80d6-5fde950acb6b completed exit 0 but runtime linked flavor missing; corrected with L6.2a linker flags, separate linked build and native version/metadata checks passed. Stage post-integrity passed. Capability sets zero, remount rejected, original host paths absent, socket connect errno 101. Nested user namespace remains allowed in diagnostic sandbox; capability drop alone insufficient. External writer fixture detects persistent mutation but demonstrates host backing bytes remain mutable. Two specialist tests passed. Evidence /tmp/tunnel-l62d2.latest. Shared toolchain/module mounts not immutable, no full closure, no nested namespace denial or ABA protection; L6.2d.2 open, production NO-GO.

### L6.2d.2 seccomp prototype verification
Seccomp-enabled fresh-cache runtime build f8715bb2-1453-4c1a-9a0b-3a548dd1a241 exit 0; native version, metadata and stage post-integrity passed. Native ARM64 libseccomp filter denies namespace flags, clone3 returns ENOSYS, mount APIs denied; all eight flag probes and child inheritance passed. Added run_filtered fail-closed wrapper, mocked export failure and empty filter prevented subprocess launch. Existing successful build used manual filter insertion; wrapper end-to-end build pending. Read-only ext4/verity capability inspection only, no enablement. Evidence /tmp/tunnel-l62d2-seccomp.latest. Host writer/ABA, full ABI coverage, general syscall confinement and immutable toolchain/module snapshots remain open. Production NO-GO.

### L6.2d.2 integrated wrapper and verity feasibility
Fresh-cache run_filtered runtime build 8c80f76d-5fae-40bb-82b2-4429a4a14c40 exit 0; version, metadata and source stage post-integrity passed. Actual malformed BPF rejected by bubblewrap (exit 1), no payload output. Native fs-verity ioctl fixture compiled using local Linux header; enable returned EOPNOTSUPP on /dev/sda1 ext4, exit 2. Measure, write denial and replacement tests therefore not executed. No filesystem configuration changes. Evidence /tmp/tunnel-l62d2-wrapper.latest. Native ARM64 only; complete ABI validation pending. Directory entry replacement and ABA remain unresolved; even supported fs-verity would protect inode content rather than pathname binding. Production NO-GO, L6.2d.2 open.

### L6.2d.2 sealed image feasibility
Existing mksquashfs generated isolated fixture. Native memfd all four seals set; pwrite, grow and shrink denied, child inherited FD write denied, source mutation and original image pathname replacement did not change sealed bytes. Private user/mount/network namespace squashfs loop mount failed exit 32 (loop setup); no squashfuse or mkfs.erofs found. No global filesystem configuration changed. Native ARM64 header ABI fixture passed audit arch c00000b7, seccomp_data offsets 0/4/16 size64, clone220 clone3 435 unshare97 setns268. Evidence /tmp/tunnel-l62d2-sealed.latest. Sealed image bytes only, not mounted build closure or full ABA protection; ABI fixture not exhaustive. L6.2d.2 open, production NO-GO.

### L6.2d.2 FUSE sealed input feasibility
Existing fusermount/fusermount3 and libfuse3 runtime available; development headers and cached Go FUSE module not found in scoped search. Private user/mount/network namespace native FUSE mount passed. Independent raw Linux FUSE protocol single-file fixture served main.go solely via sealed memfd pread; source mutation, pathname replacement and restoration did not change mounted reads; direct memfd write and mounted write rejected. Evidence /tmp/tunnel-l62d2-fuse.latest. Fixture only, not production implementation or actual compiler build; no readdir/full tree, daemon confinement or hostile same-UID process protection, full ABA proof pending. No downloads or global configuration changes. L6.2d.2 open, production NO-GO.

### L6.2d.2 independent FUSE daemon
Original threaded fixture cb4a4552-d078-45e1-9cbf-417cda7e49b7 blocked in kernel_clone/request_wait_answer; authorized targeted SIGKILL, parent exit137, child1514101 remained D state with private mount cleanup unverified. Preserved deadlock evidence. Independent forked daemon fixture fresh-cache Go module build exit0, binary SEALED_BUILD_PASS after original source mutation, explicit unmount and waitpid returned. Four unit tests pass including manifest digest/mode mismatch, short and inconsistent protocol header, resource limits and links. Evidence /tmp/tunnel-l62d2-process.latest. Manifest expected map optional; complete canonical source binding, daemon supervisor/failure cleanup, bounded request processing and hostile host boundary remain pending. No global filesystem changes. L6.2d.2 open, production NO-GO.

### L6.2d.2 supervisor prototype
Verified sole mountinfo association PID1514101 mount1630 device0:66 old fixture, aborted only connection66; PID and connection disappeared, connection54 preserved. Snapshot now requires canonical JSON file digest/mode map, rejects mismatch, indexed directory children and strict lookup framing. Four unit tests pass. Added private namespace forked daemon context supervisor; normal read/unmount and SIGKILL daemon cleanup fixture passed. Evidence /tmp/tunnel-l62d2-supervisor.latest. Canonical map not yet full source_provenance schema binding; supervisor does not monitor compiler or propagate unexpected daemon exit, cleanup error handling and bounded reap incomplete, no hardened daemon confinement or integrated runtime build. L6.2d.2 open, production NO-GO.

### L6.2d.2 runtime integration evidence
Runtime FUSE-backed source build a4de965b-ea4c-4daf-918e-9dec766f7dcc exit0, 44.175s, source script hashes verified, native metadata linux/arm64 Go1.27.5 runtime, binary SHA256 528b9b21a613e614d8e2407d392637baa7c5e57ea240cd9b939852eb2383198a, stderr empty, mount and connection cleanup verified. Evidence /tmp/tunnel-l62d2-runtime.latest. Subsequent shared filtered_command refactor and actual isolated compiler exit7/daemon SIGKILL fault fixture pass, unit tests 4+2 pass, evidence /tmp/tunnel-l62d2-fault.latest. Runtime binary predates refactor. Fault fixture uses shell exit rather than compiler and early daemon death rather than active compiler fault. Daemon dedicated seccomp, full bounded shutdown, expanded protocol/resource fixtures, final integrated rerun and toolchain/cache immutability pending. L6.2d.2 open, production NO-GO.

### L6.2d.2 final runtime and policy evidence
Final integrated runtime build 2f968b53-b2c3-43d4-87ab-cfaf3db44d7c exit0 39.325s, source hashes5/5, native metadata verified, binary byte-identical to prior build SHA256 528b9b21a613e614d8e2407d392637baa7c5e57ea240cd9b939852eb2383198a. Dedicated daemon default-deny filter isolated probe denies open/socket/fork; actual Go invalid source compiler failure, live Go process daemon SIGKILL, stopped daemon shutdown deadline fixtures pass. Evidence /tmp/tunnel-l62d2-final.latest and /tmp/tunnel-l62d2-policy.latest. Existing connection54 preserved. Five protocol unit tests pass. Active Go process fixture confirms Popen alive but not compiler subprocess entry; direct mounted fixture not supervised_build. FD close implementation exercised by successful build but exact FD set not independently measured. Reap deadline tested, kernel unmount and all cleanup not hard bounded. Source snapshot predates test-only edit; toolchain/cache remain mutable host bind mounts. L6.2d.2 remains open for deterministic compiler entry, supervisor failure fixture and FD policy verification; production NO-GO.

### L6.2d.2 scoped local acceptance / L6.2d.3 plan
Actual supervised_build invalid Go source failure and deterministic non-version compile invocation toolexec wrapper barrier daemon SIGKILL pass; barrier precedes compiler executable entry, not internal compiler execution. Independent daemon fd directory lists exactly 3 and 5; targets not independently resolved. Mount cleanup and connection54 preservation verified. Final protocol/executor unit tests 5+2 pass. Final build source hashes5/5; historical evidence audit preserved at /tmp/tunnel-l62d2-close.latest (audit.json): all historical non-script evidence matched, eight historical mutable script references differ after subsequent edits; no claim of historical source reconstruction. Current close evidence12/12. Scoped local source-only sandbox prototype accepted, not production hardened: unmount/kernel waits not hard bounded, cleanup error precedence and late daemon exit race remain, FUSE protocol subset/stateless handles, mutable metadata and directory capture limitations, native ARM64 only, host toolchain/module backing mutable. No release gate. L6.2d.3 next: inventory Go distribution including compiler/linker/stdlib, Node executable/runtime shared libraries and PNPM distribution; resolve symlink and executable policies, bind exact manifests, design sealed or independently protected toolchain storage with explicit size budgets, test replacement/ABA and actual isolated builds. L6.2d.4 dependency cache isolation remains separate. Production NO-GO.

### L6.2d.3a Go distribution inventory (initial)
Native Go1.27.5 linux/arm64 GOROOT canonical inventory capture and independent verification passed: 12105 regular files,1382 directories,221814780 logical bytes,12 owner-executable files, no symlinks/hardlinks. Ten required native tools ELF64 AArch64 no INTERP/NEEDED per readelf; other executable files not ELF-audited. Runtime offline go list selected 231 standard packages,1323 files,13730628 bytes; ten tools87428282 bytes; union101158910 bytes, not complete runtime closure (configuration, tool subprocesses, implicit reads and other flavors pending). Three negative tests pass. Evidence /tmp/tunnel-l62d3a.latest. Inventory uses two-pass comparison, not atomic or signed origin; GVM launcher separately hashed, actual GOROOT binary selected. Full distribution exceeds source64MiB/10000-entry limits. Prefer separate explicit toolchain budget and full distribution sealing over unproven minimal closure; assess memory/storage and executable semantics before implementation. L6.2d.3a open for exact ELF parser, version binding, remaining executable classification and multi-flavor closure. Production NO-GO.

### L6.2d.3a scoped local acceptance
Go1.27.5 VERSION and actual native launcher version match. Direct ELF64 little-endian AArch64 ET_EXEC header/program-header parser checks bounds, executable entry, rejects PT_INTERP/PT_DYNAMIC; ten native tools pass. Two remaining executable wasm scripts classified /usr/bin/env bash, outside native build scope. Canonical capture/verify pass. Offline standard selected closure full234 packages/1350 files/14108393 bytes; runtime and runtime-cloudflared each231/1323/13730628; union1350. Five negative/unit tests pass. Actual full GOROOT sealed memfd FUSE fixture 222781569 bytes incl966789 metadata,13488 entries, four seals, native go/compile/link version execution and mount cleanup pass, candidate limits256MiB/20000 entries only fixture. Evidence /tmp/tunnel-l62d3a-final.latest. Scoped local inventory/feasibility accepted; no actual compiler build from sealed GOROOT yet, no atomic or authenticated distribution receipt, ELF parser is static native subset not general dynamic dependency resolver, version execution trusts installed launcher, selected stdlib inputs not complete read closure, no RSS/concurrency cap or directory/full mode binding proof. d.3b next Node executable/ELF interpreter/shared libraries and runtime closure. Production NO-GO.

### L6.2d.3b initial Node startup closure
NVM Node22.23.5 actual vs project pin22.23.3 mismatch retained. NVM prefix707MiB includes unrelated global tools, not clean distribution. Node122295568 bytes; loader --list with empty env and readelf recursive DT_NEEDED closure seven libraries4699856 bytes, no RPATH/RUNPATH, resolved paths and hashes captured and independently verified. Canonical node startup manifest /tmp/tunnel-l62d3b.latest. Rollup ARM64 GNU addon observed in existing adminui node_modules, readelf and hash saved; not loaded or full addon closure. strace startup Intl/crypto/TLS probe identifies ld.so.cache, openssl.cnf, UTC zoneinfo and proc/cgroup inputs. Three negative tests pass. Readelf text parser and host loader resolution diagnostic only, symlink chain not fully bound, no sealed dynamic loader execution, no full distribution or actual UI build trace, no strict pin acceptance. Next stage isolate explicit loader --inhibit-cache --library-path, bind exact symlink topology and data policy, verify addon load and negative cases. L6.2d.3b open; production NO-GO.

### L6.2d.3b sealed startup diagnostic
Direct ELF64 AArch64 program-header/dynamic-table parser, symlink chain recording and strict pin rejection implemented. Actual22.23.5 vs pin22.23.3 explicitly diagnostic. Canonical capture/verify passed. Private FUSE sealed snapshot 11 files128812957 payload bytes (Node, seven libraries, Rollup addon, UTC, OpenSSL config), candidate160MiB. Explicit loader --inhibit-cache --library-path /closure/lib resolves all seven libraries inside snapshot; no host /lib or ld.so.cache; missing search directory fails. Intl UTC, crypto52, TLS116 roots, Rollup addon six exports loaded. Six unit tests pass; 11 evidence hashes verified /tmp/tunnel-l62d3b-sealed.latest; connection54 preserved. Runtime data policy is fixture-specific, not complete traced allowlist: OpenSSL config includes not independently resolved, proc/dev remain kernel inputs, no actual UI build, no individual missing-library or sealed replacement fixture, no full dynamic ELF adversarial coverage. Pin policy currently helper not mandatory executor gate. d.3b remains open for final negative fixtures and policy binding; production NO-GO.

### L6.2d.3b scoped local acceptance
Scoped node_executor command construction rejects pin mismatch by default; explicit diagnostic override only. Config policy rejects host OpenSSL configuration variable references, includes and module directives conservatively; fixture uses sealed explicit empty diagnostic config, effective-inputs.json binds bytes. Seven individual missing library failures, staged libc replacement/restore with sealed SHA256 unchanged, Rollup xxhashBase16 actual invocation pass. Eight unit tests including dynamic bounds/tags/string table and config policy pass. Mount cleanup and connection54 preserved. Evidence /tmp/tunnel-l62d3b-close.latest with script copies; previous sealed evidence test script hash differs after added tests. Scoped startup/loader feasibility accepted, not production executor: manifest supplied by caller, no mandatory full snapshot binding in command helper, config lexical subset not general parser, no full runtime data trace or actual UI build, actual Node22.23.5 differs from pin22.23.3. d.3c next inventory Corepack/PNPM cached distribution, native executable dependencies, package manager pin and integrity, offline launch closure, symlink and shell launch policy, distinguish store/dependency closure d.4. Production NO-GO.

### L6.2d.3c initial cached distribution inventory
PNPM12.14.0 and Corepack0.36.0 canonical inventories captured and independently verified (550/58 entries,48391782/607299 logical bytes). Pin and .corepack receipt agree, not independent tarball/native download integrity proof. Native AArch64 dynamic ELF has six direct dependencies already in Node startup closure, no RPATH/RUNPATH. Executable shebang classification recorded; shell/python/pwsh and shebang-less placeholders not full interpreter closure. Host direct native and Corepack offline version probes pass. Three negative unit tests pass. Combined sealed Node/PNPM/Corepack private namespace probe execution 02517037-aa84-4bff-8fc6-3c170b88ac61 pending, evidence /tmp/tunnel-l62d3c.latest, initial evidence includes script copies. No dependency store changes. d.3c remains open; production NO-GO.

### L6.2d.3c offline resolution investigation
Original sealed invocation execution 02517037-aa84-4bff-8fc6-3c170b88ac61 still running at inspection; native and Node bootstrap exit0 version12.14.0 but both attempted registry metadata resolution and emitted DNS failure warnings. Corepack final result pending; do not restart original. Independent offline config probe npm_config_offline=true in private network namespace execution 6d4fd7d1-307a-493a-a5d1-c4abfff251e4 pending, evidence /tmp/tunnel-l62d3c-policy.latest. Shell interpreter canonical records for /bin/sh -> /usr/bin/dash and /usr/bin/env, both AArch64 dynamic ELF requiring libc and loader already in Node closure. Native downloader source verifies registry signature and tarball integrity then removes temporary tarball; no independent retained native origin receipt found. Native SHA256 and receipt/downloader hashes saved. No offline fix accepted yet; missing native, host fallback, replacement and sealed shell fixtures pending. Production NO-GO.

### L6.2d.3c completed initial probes
Both original executions 02517037-aa84-4bff-8fc6-3c170b88ac61 and 6d4fd7d1-307a-493a-a5d1-c4abfff251e4 completed exit0; all three sealed invocations and npm_config_offline=true returned12.14.0 but attempted registry metadata DNS resolution, offline gate failed. Independent candidate PNPM_CONFIG_MANAGE_PACKAGE_MANAGER_VERSIONS=false probe a83d8130-f552-4843-aa81-ec81599f2e5b pending; not accepted. No original rerun. Existing FUSE connection54 preserved. Sealed shell, missing native, fallback and replacement still pending.

### L6.2d.3c offline switching correction
Execution a83d8130-f552-4843-aa81-ec81599f2e5b exit0 but PNPM_CONFIG_MANAGE_PACKAGE_MANAGER_VERSIONS=false still emits registry DNS warning. Actual --pm-on-fail=ignore passes native probe and three sealed native/Node/Corepack invocations with exact version12.14.0 and empty stderr. Scoped pnpm_executor.validate checks caller-supplied canonical manifest, project pin, expected file hashes and native hash binding before fixture invocation. Sealed dash/env execution, host /usr/lib absent, staged native replacement/restore hash stable, missing native bootstrap exits1 offline download refusal. Evidence /tmp/tunnel-l62d3c-fixed.latest with script copies. No syscall network trace yet, no mandatory command wrapper, complete expected map/schema/mode binding or upstream native receipt, no full shell utility closure or actual UI build. d.3c remains open for final executor negative fixtures and review. Production NO-GO.

### L6.2d.3c scoped local acceptance
Version-only run_version entry validates canonical top-level schema, project pin, exact regular file set, normalized sealed modes, SHA256 and full PNPM/Corepack file maps before fixed invocation with --pm-on-fail=ignore. Three actual sealed invocations pass exact12.14.0, empty stderr; strace -f network traces native11/node37/corepack41 lines, no AF_INET/AF_INET6 observed, local NETLINK activity only for network sends. Four negative cases reject pin, schema and two expected file-set mismatches (not independent physical missing/unexpected fixtures). Prior actual missing native, shell and replacement fixtures retained. Evidence /tmp/tunnel-l62d3c-close.latest 15 hashes; connection54 preserved. Scoped version probe accepted, not general non-bypassable production executor: trusted caller supplies manifests/mount, no authenticated receipt, directory topology not fully bound, no actual UI build or full shell utility closure. d.3d next unified sealed storage, separate budgets, manifest binding, lifecycle and resource limits; production NO-GO.

### L6.2d.3d.1 unified storage planning
Added scripts/toolchain_storage.py plan and thread-safe Budget/Lease primitives; six tests pass for dedup, group/global limits, invalid paths, digest size/ancestor conflicts, exception/idempotent release and concurrent reservation. Historical Go/UI manifests yield 12105/519 files, logical221814780/177960844 bytes, 12348 unique blobs398112285 bytes, dedup saving1663339, canonical plan3609569 bytes. Candidate group256/224MiB global480MiB; planning counts logical group bytes and unique payload plus plan JSON, not actual memfd metadata/RSS. Evidence /tmp/tunnel-l62d3d1.latest seven hashes with script copies. UI sizes from retained stage, not fresh hash verification; directory topology and origin manifest digest binding pending. Plan does not yet deduplicate actual FUSE bytes.
Storage contract: reserve before allocation, charge actual sealed bytes including metadata, release only after final daemon/consumer and FD close; no sharing mutable path or unverified blob; digest/size verified on ingestion, per-view mode independent; owner holds snapshot, borrowers explicit scoped leases, reject new borrowers after closing, executor accepts only live verified mount handle and bound manifest, failure cleanup in reverse order. Global budget must include concurrent construction and retired live generations; no claim of RSS cap. Existing Snapshot metadata mutable, close non-idempotent, walk errors ignored; supervisor unmount failure can skip cleanup, daemon readiness/join and hard kernel deadlines incomplete; seccomp native allowlist not FD-specific. d.3d.2 next actual dedup sealed storage and reservation transfer; d.3d.3 lifecycle; d.3d.4 executor binding; d.3d.5 cleanup/accounting; d.3d.6 integrated acceptance. Production NO-GO.

### L6.2d.3d.2 initial sealed blob implementation
SealedStore streams 1MiB chunks, verifies each file digest/size/owner executable and fstat identity, writes unique blobs once, records view paths, directory names, origin raw SHA256 and offsets in sealed metadata. Actual Go/UI combined store 402808581 bytes including 4696296 metadata, unique payload398112285, reservation equals fstat size, seals15, read Go VERSION and close budget0. One compound fixture passes replacement, digest rejection, write seal, idempotent close, concurrent construction/close and capacity rejection. Evidence /tmp/tunnel-l62d3d2.latest eleven hashes with script copies. Not yet FUSE-backed: read helper parses metadata each call and returns entire file; mutable Python metadata, no borrower lifetime or transfer token, origin digest not independently validated against group projection, directory topology captured rather than independently expected, no dirfd traversal defense or post-walk topology check. Candidate global480MiB includes actual memfd bytes but not heap/page overhead; group limits logical payload only. Reservation held during ingestion and owner lifetime, not separate transfer API. d.3d.2 remains open for hardening and FUSE adapter before lifecycle stage. Production NO-GO.

### L6.2d.3d.2 scoped local acceptance
Actual unified StoreFuse mount in private namespace reads Go VERSION/bin/go and UI bin/node with expected hashes and executable modes. Same memfd402808581 bytes, seals15, budget exact then0, connection54 preserved. Added lease transfer, bounded read128KiB, read-only metadata property, tuple/mappingproxy FUSE indexes, component-wise DirFD O_NOFOLLOW open, optional expected directory comparison, explicit Go/UI origin projection check in acceptance caller. Twelve tests pass (6+1+5); evidence /tmp/tunnel-l62d3d2-fuse.latest 22 hashes with source copies. Scoped storage/FUSE feasibility accepted. Remaining: origin binding and expected topology optional/caller-enforced, UI origin omits sizes (verified at ingestion), topology historical not independent trusted source, root descriptors not held across entire ingestion, no postwalk topology check, Python attributes reassignable, borrowed FUSE descriptor lifetime caller-managed, no daemon join/cleanup hardening or production executor binding. d.3d.3 next owner/borrower state machine and mount lifecycle; production NO-GO.

### L6.2d.3d.3 initial lifecycle implementation
Owner ACTIVE/CLOSING/CLOSED, generation equality admission, borrower count, deferred close and mount lease; three deterministic unit tests active borrower, retired reservation and concurrent close pass. Supervisor readiness pipe after seccomp, two-second readiness wait, unmount failure no longer immediately skips FD close/join. Actual private FUSE normal/crash/SIGSTOP deadline fixtures pass, elapsed .015/.015/2.022s, joined and budget0. Evidence /tmp/tunnel-l62d3d3.latest 14 hashes with script copies. Remaining critical gaps: crash fixture verifies cleanup not error propagation; readiness is daemon policy readiness not kernel INIT completion; unmount failure not fault-injected; if daemon cannot join, mount_owner currently releases borrower on exception, must retain reservation/quarantine until confirmed join; generation IDs caller supplied, no manager ABA fencing, direct store close bypass remains. No hard bound on kernel mount/unmount, no full regression yet. d.3d.3 open, production NO-GO.

### L6.2d.3d.3 quarantine and readiness hardening
Added CleanupPending with explicit nonblocking reap, Owner quarantine retains mount borrower, Manager opaque generation tokens, store ownership claim rejects public direct close, FUSE INIT reply readiness. Actual normal/crash/deadline fixtures pass (.015/.006/2.025s), crash observed via waitid barrier and propagated at context exit; join and budget0. Seven suites 26 tests pass (4+3+6+1+5+5+2). Join pending and unmount retry tests are injected mocks, not actual supervisor syscall failure; unmount test covers CleanupPending.reap only. Remaining issues: reap currently calls close even for active owner and concurrent reap can race; pending unmount retry may block and path identity not fenced; waitpid/kill unexpected exceptions can bypass quarantine; manager doesn't retain retired owner registry, no automatic reaper; public Python internals still bypassable; no full real build regression. d.3d.3 remains open. Evidence /tmp/tunnel-l62d3d3-hard.latest 39 hashes, source copies. Production NO-GO.

### L6.2d.3d.3 final candidate, gate pending
Manager retains retired owners and serializes explicit reap; active owner no longer closed by reap. Mount namespace inode/mountinfo ID comparison before detach, unexpected join/kill exceptions retain CleanupPending. Actual normal/crash/deadline fixtures pass. Seven suites 29 tests pass, including concurrent manager reaping, active preservation and mocked mount identity mismatch. Remaining: check-to-unmount race (not atomic), supervisor syscall failure injection still incomplete, pending reap exceptions may delay other owners, no automatic reaper, actual build uses sealed source with read-only host toolchain/module mounts rather than unified sealed toolchain. Build execution 7df1b107-d052-48a8-8250-020ab0cd29c9 running; do not duplicate. Evidence /tmp/tunnel-l62d3d3-close.latest partial manifest. d.3d.3 open; production NO-GO.

### L6.2d.3d.3 scoped local closure
Execution 7df1b107-d052-48a8-8250-020ab0cd29c9 completed0 in39.230s. Sealed source runtime build with read-only host Go/modules, binary SHA256 528b9b21a613e614d8e2407d392637baa7c5e57ea240cd9b939852eb2383198a, version0.0.23 full HEAD3768a3da30447a4f66972ac93b304f0ed1f909ea, go1.27.5 linux arm64 v8.0 CGO0 flags expected. Captured source manifest SHA256 71af46afd16cbe9b8a91f6b46c911ac3abf5ef60591a2850afd88d71e83c3f0c, all832 staged file hashes verified (not current mutable tree). Actual private FUSE supervisor unmount return failure and waitpid exception injection both retain quarantine and reservation then reap to zero; first fixture attempt failed readiness due overly broad CDLL mock, retained red evidence, corrected mock delegates non-libc libraries, both pass. 29 unit tests and three prior actual fixtures pass; 39 partial+20 final evidence hashes verified, connection54 preserved. Scoped cooperative private namespace lifecycle gate closed; mount ID check-to-unmount TOCTOU not atomic, reaper explicit not autonomous, unexpected reap errors can delay others, no hostile Python caller or hard kernel deadline guarantee, unified sealed toolchain build pending. d.3d.4 next mandatory executor binding. Production NO-GO.

### L6.2d.3d.4 initial unified executor
scripts/unified_executor.py run uses manager generation admission, SHA256 of sealed metadata, mount lease, fixed version-probe commands, private bwrap namespace and existing seccomp filter. Actual unified Go/Node/PNPM native/Corepack probes return go1.27.5 linux/arm64, v22.23.5, 12.14.0, 12.14.0; final budget0, connection54 preserved. Four unit tests pass stale generation, digest mismatch, invalid version path, mocked cancellation/crash process cleanup. Evidence /tmp/tunnel-l62d3d4.latest 16 hashes with source copies. Open: caller-supplied digest/version not yet bound to trusted origin policy, Node pin diagnostic not explicit in API, output versions not independently checked, raw private command helper and legacy executors remain callable, mount target caller-controlled, no actual active cancellation/crash fixture, subprocess cleanup failure not quarantined, no full build or syscall trace. Scope cooperative version probes only; production NO-GO.

### L6.2d.3d.4 policy prototype
ExecutorManager provisions expected digest and version policy, explicit Node diagnostic override, fixed command admission and temporary mount target; checks exact output. Four actual unified version probes under strace completed0 (execution 0c814373-8fc6-424d-becc-57c3140ac4a7), budget0, connection54 preserved. Trace496 lines network/execve includes host Python startup and sealed Go telemetry subprocess; sealed executable paths observed, not full file-open/library fallback proof. Seven unit tests pass. Evidence /tmp/tunnel-l62d3d4-policy.latest 19 hashes. Trusted provisioning still caller-supplied, actual test digest derived from store, no independent authority; legacy run callable, process cleanup quarantine and real active cancellation/crash barriers not implemented. TemporaryDirectory cleanup on quarantine needs explicit retention. d.3d.4 open, production NO-GO.

### L6.2d.3d.4 process quarantine candidate
Added ProcessPending, deferred owner borrower retention on kill/wait exception, explicit mount directory retention and manager reap, cooperative legacy run admission flag. Nine unit tests pass, including direct default legacy denial and mocked pending poll. Evidence /tmp/tunnel-l62d3d4-quarantine.latest 15 partial hashes. Full openat/openat2/network/execve trace running execution 517d357e-0b99-412b-9071-7eef32c23e05; do not duplicate. Remaining: independent authority and actual active cancellation/crash fixtures not implemented; admission flag bypassable; process group descendants not proven gone by poll; retained pipes need explicit close on deferred reap; owner replacement race in target retention and borrow acquisition needs correction; actual cleanup failure injection pending. d.3d.4 open, production NO-GO.

### L6.2d.3d.4 deferred reap refinement
ProcessPending now checks leader exit and process group absence before closing deferred stdout/stderr; manager install/close serialized with execute/reap to avoid replacement target attribution race in cooperative API. Nine unit tests pass, evidence /tmp/tunnel-l62d3d4-reap.latest 13 hashes. Group absence is not descendant proof (setsid escape/PID reuse), normal cleanup path still needs group check, deferred kill retry absent. Independent authority and actual active fixtures remain open. Existing full trace execution 517d357e-0b99-412b-9071-7eef32c23e05 still running at inspection, trace16MiB, sealed Go exec observed; no duplicate launch. d.3d.4 open, production NO-GO.

### L6.2d.3d.4 trace stall and authority loader
Execution 517d357e-0b99-412b-9071-7eef32c23e05 running, trace16139101 bytes stopped at sealed Go execve; strace1668913 request_wait_answer, bwrap1669159 do_wait, Go1669160 ptrace_stop. Suspected tracer/FUSE deadlock, not proven. Connections54 and66 observed; no termination or duplicate. Diagnostic evidence /tmp/tunnel-l62d3d4-trace-diagnosis.latest. Added executor_authority.py canonical read-only policy loader with externally supplied SHA256 pin, strict schema/version and nofollow; ExecutorManager.from_authority; one test passes positive, wrong digest, writable file. This is a provisioning interface, not an independently established trust root; direct constructor still callable. Actual cancellation/crash/cleanup fixtures and containment remain open. Production NO-GO. Recommend authorize targeted tracer detach/cleanup after identity verification, then trace only sandbox child with FUSE daemon outside traced process tree.

### L6.2d.3d.4 targeted trace recovery
Authorized cleanup verified parent tree and mountinfo device0:66 in tracer and sandbox; aborted only connection66 and SIGINT tracer. Execution 517d357e-0b99-412b-9071-7eef32c23e05 failed1 as expected, all seven tracked PIDs absent, connection54 preserved. Executor-only strace option now wraps bwrap after FUSE mount; actual four probes pass, budget0, 562 trace lines, no AF_INET matches, Node sealed libc/libstdc++ opens observed; host bwrap loader opens host libc before sandbox, not a complete file access policy proof. Evidence /tmp/tunnel-l62d3d4-childtrace.latest; ten unit tests pass. Trace path trusted diagnostic caller only. Actual active cancellation/crash/cleanup fixtures, independent trust root, normal/deferred containment consistency still open. Production NO-GO.

### L6.2d.3d.4 active fault fixtures
executor_active_fixture.py runs real private namespace sealed store/FUSE mount and actual host test child with marker barrier; launch is substituted (not actual sandbox toolchain command), cleanup wait failure injected. Cancellation, daemon SIGKILL, ProcessPending all pass, final budget0 and child exited, deferred target removed. Evidence /tmp/tunnel-l62d3d4-active.latest, 21 hashes, ten unit tests pass, connection54 preserved. Remaining actual sandbox workload barrier, normal/deferred containment consistency, independent trust root and complete file access allowlist. Production NO-GO, d.3d.4 open.

### L6.2d.3d.4 trace allowlist candidate
Added GOTELEMETRY=off and NODE_DISABLE_COMPILE_CACHE=1, trace_allowlist.py and three negative/positive tests. Actual four sealed version probes pass, budget0, connection54 preserved; 72 successful post-sealed-exec opens, zero candidate violations, 13 unit tests pass, 28 evidence hashes /tmp/tunnel-l62d3d4-allowlist.latest. Node compile cache absent in observed trace; Go telemetry still writes and spawns child, setting ineffective. Validator is observational, broad /proc and /tmp prefixes, not PID-aware, incomplete syscall/unfinished line coverage, not enforcement. Actual sandbox barrier, containment consistency and independent authority mandatory binding remain open. Production NO-GO.

### L6.2d.3d.4 telemetry mode fix
Go1.27.5 actual vendored telemetry dir.go Mode reads mode file, missing defaults local; GOTELEMETRY is non-settable. Executor uses XDG_CONFIG_HOME=/policy and bwrap ro-bind-data off mode file from temporary FD, retains Node disable cache. Four actual sealed probes pass, no observed telemetry writes/child or Node compile cache, 67 successful post-exec opens zero candidate violations, 13 unit tests pass. Evidence /tmp/tunnel-l62d3d4-telemetry.latest 29 hashes including actual source. Policy FD is temporary trusted supervisor input, not sealed store. PID-aware parsing, exact allowlist, actual sandbox barrier, containment consistency, mandatory independent authority remain open. Production NO-GO.

### L6.2d.3d.4 trace reconstruction
Per-PID unfinished/resumed reconstruction, exact observed file/exec allowlist for pinned PNPM12.14.0, reject unmatched/pending and non-read opens except dev/null. Historical four telemetry-fixed traces copied and re-audited: initial Corepack /proc/version_signature violation retained, explicitly admitted as kernel version information, final 67 successful opens zero violations. Five parser tests, 15 total unit tests pass. Evidence /tmp/tunnel-l62d3d4-parser.latest 25 hashes. Still global post-first-exec boundary, not full PID lineage; no full syscall coverage or enforcement. Telemetry manifest binding, actual sandbox barrier, containment consistency and independent mandatory authority remain open. Production NO-GO.

### L6.2d.3d.4 telemetry authority binding candidate
Authority schema requires telemetry_sha256 matching off; executor checks digest before command admission. Four actual unified probes via from_authority pass, budget0; 15 unit tests pass. Evidence /tmp/tunnel-l62d3d4-binding.latest. Test policy generated from current store digest, not independent deployment authority; direct constructor can supply same digest, raw run remains callable. No new containment or sandbox barrier or PID lineage implementation in this round. Production NO-GO, d.3d.4 open.

### L6.2d.3d.4 actual sandbox active barrier
executor_active_fixture.py now stages scoped sealed Node binary/libs/project metadata, real bwrap and real Popen, test-only Node script emits ACTIVE then remains live. Cancellation, daemon SIGKILL with waitid WNOWAIT exit barrier, injected proc.wait failure all pass and release budget. Initial crash classification race preserved; deterministic daemon exit barrier added to fixture, not a production race fix. Evidence /tmp/tunnel-l62d3d4-sandbox-retry.latest. Scoped subset store and caller-derived digest, not full independent authority. Normal/deferred containment consistency and PID lineage remain open. Production NO-GO.

### L6.2d.3d.4 bounded process containment candidate (2026-12-20)

Post-communicate daemon waitid recheck; shared normal/deferred group absence check with 500 ms bounded polling, atomic retained owner lease, original fault classification preserved with ProcessPending cause. Actual sealed Node/bwrap cancellation, daemon crash and injected wait failure passed; real leader exit and remaining sleeping descendant fixtures passed. Scoped unit suite 18/18, fixture exit 0. Evidence: /tmp/tunnel-l62d3d4-recovery.2A65UXNz (15 SHA-256 entries verified). Earlier failed attempt retained separately. Group diagnostics record PID/state/PPID/PGID/SID/start time. No signal after leader reap. Group absence is not hostile descendant containment or PID lineage proof; cleanup failure remains injected. Independent authority, admission bypass, lineage and integrated regression remain OPEN; production NO-GO.

### L6.2d.3d.4 historical authority admission candidate (2026-12-20)

Public constructor and legacy run (including _admitted=True) reject; factory compares loaded policy to fixed historical diagnostic policy. Install checks pinned historical metadata digest and Go/UI origin digests. Scoped unit tests 18/18; actual Go, Node, PNPM, Corepack probes all passed and storage RELEASED. Evidence /tmp/tunnel-l62d3d4-authority.4j9qHZMm. Historical anchors are local evidence, not externally signed production authority. Private Python plumbing remains callable by trusted in-process code; subset fault fixture explicitly uses private configuration and is not authority acceptance. Node pin mismatch diagnostic only. PID lineage and integrated regression remain OPEN; production NO-GO.

### L6.2d.3d.4 PID lineage candidate (2026-12-20)

Trace includes clone/clone3/fork/vfork/execveat/exit and strace PID namespace decoding. Reconstruct unfinished/resumed at syscall start; parent mapping, inherited per-PID sealed state, unknown/retired PID rejection, successful unapproved exec rejection. Four actual probes and five process fault/containment fixtures passed; 67 opens, zero audit violations. Evidence /tmp/tunnel-l62d3d4-lineage-decode.S3xIetT6. Observational only: PID reuse rejected conservatively, namespace decode missing can cause rejection, syscall-start ordering is not full causal proof, no runtime enforcement. Integrated acceptance remains OPEN; production NO-GO.

### L6.2d.3d.4 integrated regression candidate (2026-12-20)

Nested PID namespace missing translation rejected, retired PID reuse rejected, interleaved trace and multiple pending cross-generation lease fixtures added. Scoped tests 26/26; four actual probes and five fault/containment fixtures rerun. Full Python discovery 137 tests, 1 failure (prepare_sbom_source legacy import), 1 import error (zstandard missing); no skips added. Evidence /tmp/tunnel-l62d3d4-integrated.WKHJHK1Z. Full gate OPEN pending diagnosis; production NO-GO. Namespace inference is scoped to observed clone flags/decoded returns, not a general kernel lineage proof.

### L6.2d.3d.4 scoped local acceptance CLOSED (2026-12-20)

Full Python unittest discovery 136/136, zero failures/errors, exit 0, 5.583s, isolated Python 3.11.4 with zstandard 0.23.0, PyYAML 6.0.3 and msgpack 1.0.7. Baseline HEAD fixture reproduced contradictory identical LEGACY/CANONICAL constants; corrected synthetic legacy fixture only. Initial discovery counted a failed import placeholder, not an additional test. No skips or timeout increases. Final evidence /tmp/tunnel-l62d3d4-final.mFK8XpyS; integrated actual four probes, five fault fixtures, 67 successful opens/zero audit violations and 55 verified hashes at /tmp/tunnel-l62d3d4-integrated.WKHJHK1Z. Local diagnostic scope only; historical pins are not externally signed authority, trace is observational, hostile descendant containment not proven, Node pin mismatch diagnostic only. Production NO-GO; next L6.2d.3d.5 accounting. No commit/push/restart.

### L6.2d.3d.5 accounting candidate (2026-12-20)

Reservation ledger, atomic budget snapshot, stable lease transfer identity, owner accounting UUID, active/retired/quarantined classification and shared capacity contention fixtures implemented. Full Python discovery 138/138; actual four historical pinned probes and five fault fixtures pass. Evidence /tmp/tunnel-l62d3d5-accounting.tZmwS67z. 480 MiB serialized storage limit unchanged; metadata digest unchanged. Accounting covers charged serialized memfd bytes, not RSS, kernel/FUSE overhead or independent Budget instances. Owner accounting UUID is diagnostic, not admission token. Further failure injection and integrated accounting snapshots pending; stage OPEN, production NO-GO.

### L6.2d.3d.5 accounting scoped local acceptance (2026-12-20)

Full Python discovery 140/140, exit 0, 5.626s. Injected memfd allocation/write/seal, pre-close failure and lease transfer failure; concurrent snapshot 8 workers x40; cross-generation quarantine capacity fixture. Actual three sandbox fault snapshots show 126999123 charged bytes reserved/active, cleanup quarantine retains full charge, all three release to zero; five process fixtures pass. Evidence /tmp/tunnel-l62d3d5-fault.ibc49BXa; previous four pinned probes and 29 verified hashes /tmp/tunnel-l62d3d5-accounting.tZmwS67z. Close injection occurs before actual syscall; constructor combined close failure and ambiguous kernel close outcome not covered, independent Budget instances and RSS/kernel overhead not covered. Scoped candidate remains OPEN for combined constructor rollback/close failure and ownership review; production NO-GO.

### L6.2d.3d.5 combined recovery candidate (2026-12-20)

Constructor rollback retains pre-syscall close failure in Budget cleanup registry; explicit reap retries retained ownership, original error preserved. Linux consumed descriptor EINTR fixture verifies no retry and replacement descriptor survives. Full discovery 142/142, actual five process fixtures and three accounting snapshots released to zero. Evidence /tmp/tunnel-l62d3d5-combined.KqlWJ0fA. Close error distinction currently uses errno-less injected failure vs Linux syscall error; requires explicit fault type and owner close/reap transition review, automatic registry reaping integration and EBADF/other error policy before scoped closure. No production acceptance.

### L6.2d.3d.5 cleanup integration candidate (2026-12-20)

Explicit CloseNotAttempted, Linux consumed descriptor policy, Manager registered budget reap, owner close state reconciliation and cross-generation close/EBADF fixture implemented. Full Python discovery 143/143 exit 0; five actual process fixtures pass and three sandbox accounting snapshots zero. Evidence /tmp/tunnel-l62d3d5-integration.a6q1vTKm. Manager accepts explicit budget before construction, but ExecutorManager authority factory does not yet own/register the budget before first store construction; independent budget admission and shutdown registry integration remain open. Scoped closure deferred, production NO-GO.

### L6.2d.3d.5 authority budget candidate (2026-12-20)

Authority factory creates 480 MiB budget before construction, build_store uses it, install rejects foreign budget, shutdown fences new work and reaps registered cleanup. First constructor failure, foreign admission and overlapping generations fixture; full discovery 144/144, four actual historical probes, five process fixtures and three zero accounting snapshots pass. Evidence /tmp/tunnel-l62d3d5-authority.jm5qUBkd. Remaining ownership gap: successfully built but never installed stores are caller-owned and not tracked by shutdown; multiple independent authority factories each own a budget. Actual fault fixture still uses subset/private setup. Scoped closure deferred until explicit uninstalled-store contract and factory scope review. Production NO-GO.

### L6.2d.3d.5 accounting scoped local CLOSED (2026-12-20)

Process-wide shared 480 MiB authority budget, uninstalled registry, registered-only install ownership transfer and shutdown reclamation verified. Final Python discovery 144/144 exit 0 (5.575s), four historical manifest probes, 67 successful trace opens zero violations, five actual process fixtures. Three full historical authority factory sandbox fault snapshots charge 402808581 bytes each; cleanup quarantine retains full charge; all release to zero. Evidence /tmp/tunnel-l62d3d5-final.zsxIV7BP. Scope cooperative callers in one Python process, not cross-process host cap, RSS/kernel overhead, hostile caller or externally signed authority; Node mismatch diagnostic only. Fault barrier and pre-syscall close failure injection are test-only. Production NO-GO. Next L6.2d.3d.6 integrated storage. No commit/push/restart.

### L6.2d.3d.6 integrated storage initial candidate (2026-12-20)

New integrated_storage_fixture.py executes full historical authority construction, fstat/seals, actual FUSE Go/Node hashes and modes, capacity rejection during live mount, four fixed executor probes, release and full replacement, stale token rejection, new Node execution and final zero accounting. Full Python discovery 144/144; evidence /tmp/tunnel-l62d3d6-integrated.O3i8MIa6. Sequential replacement after old release, not simultaneous full generations (capacity prohibits); combined active fault/replacement and integrated shutdown acceptance pending. Fixture reuses historical check.py setup; no real dependency/build acceptance, production NO-GO. Stage OPEN.

### L6.2d.3d.6 integrated fault recovery candidate (2026-12-20)

Full historical authority cancellation, daemon crash and injected cleanup failure each reject second full construction while original reservation remains, release old generation, rebuild, reject stale token, execute replacement Node and shutdown to zero. Actual leader/remaining descendant process fixtures also pass, but use synthetic store and are not yet combined with full authority accounting. Full Python discovery 144/144; evidence /tmp/tunnel-l62d3d6-recovery.wHhv0W6o. Shutdown exercised after recovery, not while pending; pending shutdown and full authority remaining-descendant combination remain open. Stage OPEN, production NO-GO.

### L6.2d.3d.6 integrated storage scoped local CLOSED (2026-12-20)

Full historical authority storage, actual FUSE mount and real cooperative leader/remaining descendant process group fixture; explicit filesystem release barrier holds descendant through shutdown and repeated reap, admission fenced, 402808581 bytes retained in quarantine until descendant exits, final zero. Full Python discovery 144/144. Evidence /tmp/tunnel-l62d3d6-pending.nyQZkAym; prior integrated normal and fault recovery indexes /tmp/tunnel-l62d3d6-integrated.latest and /tmp/tunnel-l62d3d6-recovery.latest. Descendant fixture invokes host Python through private _invoke under actual FUSE lease, not sealed bwrap descendant; cooperative containment scope only. Actual bwrap cancellation/crash/injected cleanup verified in prior integrated recovery. No hostile descendant, kernel hang, real dependency installation/build or hosted acceptance. Production NO-GO. Next L6.2d.4 dependency isolation.

### L6.2d.4 dependency isolation initial candidate (2026-12-20)

Actual full historical authority FUSE, bwrap and seccomp via test-only private command substitution: sealed package.json write EROFS, host /home/louis absent, numeric TEST-NET connection ENETUNREACH; Go missing module GOPROXY=off fails with explicit offline env; PNPM offline fetch fails at read-only lockfile write, not missing cache proof. Full Python discovery results in /tmp/tunnel-l62d4-first.qP13KduL. Existing Go selected dependency provenance verifies extracted tree, ZIP and go.mod h1; existing PNPM provenance covers distribution not full dependency store. Next writable isolated project staging with pinned lockfile, positive/negative offline cache and tamper fixtures, production command admission and independent cache provenance. Stage OPEN, production NO-GO. No real install/build acceptance.

### L6.2d.4 staging boundary candidate (2026-12-20)

Actual per-path diagnosis: source and deps EROFS, private root writable (not host escape). Test-only command adds --remount-ro /; all three denied, workspace writable, host home absent. Four input hashes verified after offline commands. Nonempty Go cache fixture copies github.com/google/uuid v1.6.0, verifies extracted tree, ZIP and go.mod against current go.sum, actual sealed Go mod download succeeds offline; missing module rejected. PNPM frozen offline install only empty dependency graph, nonempty store and missing package acceptance pending. Full Python discovery 145/145. Evidence /tmp/tunnel-l62d4-boundary.UxP7GUlh. Host staging pins derived from fixture inputs, not independent release authority; mutable host cache copy not sealed. Stage OPEN, production NO-GO.

### L6.2d.4 PNPM offline store candidate (2026-12-20)

Host metadata75MiB and historical v11 store79MiB identified. Native read-only store attempt failed missing offline metadata; sealed Node/PNPM JS launcher with isolated writable store copy and read-only metadata succeeds actual adminui frozen offline ignore-scripts install 126 packages, downloaded0; empty store fails ERR_PNPM_NO_OFFLINE_TARBALL. Both preserve package.json/lockfile hashes. 3781 blobs match historical SHA512 inventory, 126 installed package index bindings match historical lockfile SRI/index hashes, corrupt blob rejected by independent verifier then restored. Evidence /tmp/tunnel-l62d4-pnpm.T8qAPYZQ. Corruption tested by verifier after install, not mandatory pre-admission or actual corrupt install; writable store copy, no sealed dependency cache, host fallback not separately probed in this fixture, native launcher failure unresolved. Full Python145/145. Stage OPEN, production NO-GO.

### L6.2d.4 dependency cache sealing candidate (2026-12-20)

Added pinned inventory admission and real SealedStore/FUSE fixture for Go cache, PNPM content blobs and metadata. Historical 3781 SHA512 blobs verified; current SHA256 manifest captured (not independently pinned release manifest). Logical bytes147569763; shared 480MiB budget rejects simultaneous historical toolchain and dependency cache; after toolchain release cache seals and three actual FUSE views read/hash and reject writes, final budget zero. Unit pin/corruption rejection before allocation, source mutation after sealing and release pass; full Python146/146. Evidence /tmp/tunnel-l62d4-sealing.Z45cXJHO. PNPM SQLite index not included in sealed views, no sealed-to-writable installation copy yet; actual integrated install blocked by capacity, native launcher and dedicated host fallback pending. No production admission, stage OPEN, production NO-GO.

### L6.2d.4 capacity candidate (2026-12-20)

Measured full logical548389867 unique544848646 bytes including SQLite. Full metadata-only offline succeeds; no metadata and platform-only fail. Scoped pnpm-meta-v1 TypeScript 5.7.3 projection preserves selected raw record and policy timestamps; actual sealed toolchain offline install126 downloaded0 and empty store rejected. Combined physical SealedStore six views including SQLite charges499812833 bytes under unchanged480MiB cap, remaining3503647, close zero. Separate install uses writable cache copy, not combined mount; projection not full supply-chain policy equivalence or independent authority, no production admission. Full Python results in /tmp/tunnel-l62d4-capacity.O0zn0NHH. Stage OPEN, production NO-GO.

### L6.2d.4 combined execution candidate (2026-12-20)

Actual six-view combined store under shared480MiB budget, FUSE materializes PNPM blobs and SQLite to writable isolated copy; Go cache and projected metadata directly read-only mounted. Actual Go cached download and missing module, PNPM126 packages downloaded0 and missing tarball, host home absent and root/cache EROFS, post-install manifest hashes, final zero all pass twice. Historical prior evidence combined manifest SHA256 pinned in fixture; wrong pin and corrupted SQLite rejected before reservation. Full Python147/147. Evidence /tmp/tunnel-l62d4-binding.myM4PFEG. Private test command substitution and Manager bypass historical production authority; prior evidence pin not independent signed release authority. Metadata policy success uses cached verification, not fresh policy equivalence. Writable installation copy outside sealed budget; no production admission, native launcher unresolved. Stage OPEN, production NO-GO.

### L6.2d.4 fresh policy candidate (2026-12-20)

Fresh verification excludes lockfile-verified.jsonl and uses --no-trust-lockfile. Full metadata-full, projected metadata and native launcher all fail actual offline verification with ERR_PNPM_NO_OFFLINE_META for platform dependencies; policy equivalence NOT established. Added deterministic projection binding, record bounds and timestamp/integrity/version tampering fixtures; historical TypeScript projection byte equality checked. Separate cooperative workspace reservation and post-write audit prototype, not hard disk quota or integrated lifecycle. Python149/149, evidence /tmp/tunnel-l62d4-policy.BlVzS8mT. 480MiB unchanged. Stage OPEN, production NO-GO.

### L6.2d.4 fresh metadata closure candidate (2026-12-20)

Lockfile173 versions/171 names, historical full cache only17 matching records. Acquired official npm registry HTTPS packuments, projected pinned versions with lockfile SRI/name/version/time checks, recorded source and raw/projected SHA256. Actual no cached verification and --no-trust-lockfile passes173 entries on both Node wrapper and native launcher, installs126 downloaded0. Missing TypeScript metadata actual native rejects. Projection approx2MiB; full unprojected registry baseline not yet retained/run, raw packuments hashes only, no signed independent authority or fresh combined sealed capacity acceptance. Python151 tests, evidence /tmp/tunnel-l62d4-closure.MKqt9ilg. Stage OPEN, production NO-GO, 480MiB unchanged.

### L6.2d.4 fresh combined acceptance candidate (2026-12-20)

Saved171 raw registry packuments and full eligible-version metadata plus projected173 versions; verified raw hashes and projected bytes against lockfile. Native fresh full/projected both pass173 policy entries, install126 downloaded0. Combined six-view actual sealed storage475074376 bytes, available28242104 under480MiB; native fresh173, Go positive/negative, PNPM missing tarball, boundary, corrupt SQLite rejection, release zero pass. Actual tampered metadata SRI prefix sha512->sha513 still passes PNPM fresh policy and install; pinned inventory comparison rejects, so mandatory external integrity admission remains essential. Full151 Python pass. Evidence /tmp/tunnel-l62d4-freshcombined.lXBuy7Ib. Manifest is local acquisition evidence, not signed independent release authority; full comparison excludes versions lacking integrity/time; fixture private executor substitution, workspace hard quota and production admission pending. Stage OPEN, production NO-GO.

### L6.2d.4 dependency authority candidate (2026-12-20)

Previous fresh combined run confirmed exit0, actual475074376 bytes, remaining28242104. Added separate DependencyExecutor factory with fixed historical manifest and project pins, shared480MiB budget, generation admission and fixed native PNPM/Go command construction without monkeypatch. Actual fresh173 policy/126 installs, Go cached, both missing negatives, foreign token rejection and release zero. Direct constructor/wrong manifest unit rejection. Not yet integrated into existing ExecutorManager factory or signed release authority; no hard workspace quota, actual metadata tamper and real cross-generation replacement pending. Python152 tests. Evidence /tmp/tunnel-l62d4-admission.flgWxTGI. Stage OPEN, production NO-GO.

### L6.2d.4 unified authority candidate (2026-12-20)

ExecutorManager.from_authority now admits fixed dependency policy; former DependencyExecutor is alias only. Shared manager, budget, generation and cleanup registry. Actual metadata tampering rejected with charge unchanged, second full store capacity rejected, retire/reinstall rejects stale token and new Go succeeds, native PNPM fresh173/126 downloaded0, final zero. Python152/152. Evidence /tmp/tunnel-l62d4-unified.WygFjiIH. Sequential replacement only; dependency-specific quarantine fault acceptance, hard workspace quota and signed deployment authority remain open. Stage OPEN, production NO-GO.

### L6.2d.4 dependency fault recovery (partial)
Go and native PNPM launch cancellation and injected wait failure passed in the prior fixture; actual executable observation and FUSE daemon crash passed for both with final sealed capacity released. Evidence: /tmp/tunnel-l62d4-active.TqIl1QiN. Procfs observation is not a deterministic dependency-processing barrier. Remaining descendant, shutdown while pending, cross-generation fault recovery and hard workspace accounting remain open; production NO-GO.

### L6.2d.4 — pending containment acceptance (2026-12-20)

Local scoped evidence: /tmp/tunnel-l62d4-next.a5vwu5iz. Native Go and PNPM reached PIDFD SIGSTOP
barriers and daemon-crash release; both fixture exit codes 0. Three
authority-backed combined-store scenarios passed: remaining descendant,
cross-generation recovery, shutdown while pending. Each retained
475074376 bytes under the 503316480-byte shared cap and retained its
workspace until reaping; each released to zero. Capacity rejection and
stale token rejection verified, new generation executed Go successfully.
Python regression 152/152. Descendant injection substitutes a real host
process at the launch boundary, not a native sandbox descendant or escape
proof. PIDFD observation remains timing-dependent before acquisition.
Cross-generation recovery is sequential after release, not concurrent
full-store admission. Workspace hard accounting, independent trust root,
cleanup failure atomicity and integrated build remain open. Production
NO-GO; no commit, push or service restart.

### L6.2d.4 — hard workspace prototype (2026-12-20)

Evidence: /tmp/tunnel-l62d4-workspace.ry29iwVW. Private namespace tmpfs 1 MiB actual ENOSPC;
injected unmount failure retained reservation and mount, retry released
to zero. HardWorkspace integrated into dependency executor; provisional
256 MiB per workspace / 512 MiB shared workspace budget, separate from
480 MiB sealed storage. Python regression 154/154. Full native dependency
integration with new workspace mount not yet verified. Requires private
mount namespace; production namespace admission, inode/metadata accounting,
sandbox /tmp limits, actual busy unmount and cross-generation workspace
recovery remain open. Production NO-GO.

### L6.2d.4 — hard workspace integration (2026-12-20)

Native Go/PNPM, actual EBUSY and inode ENOSPC passed at
/tmp/tunnel-l62d4-workspace-native.SHOJGCZd.
Cross-generation workspace retention and release passed at /tmp/tunnel-l62d4-workspace-cross.U2jZA829.
Final Python regression 156/156. Admission additionally rejects mount
namespace equal to visible PID 1, initial user namespace and shared/slave
propagation; this is a cooperative check, not independent namespace
attestation. Dependency /work, /deps, /tmp share bounded tmpfs; root,
closure, lib and metadata are read-only. Bubblewrap --dev and --proc
remain separate special mounts; their writable surfaces and resource
limits require runtime mount audit and further hardening. Historical
version probe path still uses separate /tmp tmpfs. No claim of complete
writable-space containment. Production NO-GO.

### L6.2d.4 — bounded mount compatibility (2026-12-20)

Evidence: /tmp/tunnel-l62d4-mount-native.XGkverR7. Historical Go/Node/PNPM/Corepack and native Go/PNPM
passed with bounded /tmp and restricted device mounts. Historical
fixture repaired to use manager-owned store instead of foreign budget.
Original failure retained. Actual mountinfo audit in
/tmp/tunnel-l62d4-mount-audit.vQZMRtEJ verified read-only root/proc
and bounded tmpfs. Namespace parent identity environment fallback is
diagnostic only, not independent attestation. Per-invocation mandatory
runtime mount audit, native descendant and deterministic exec barrier
remain open. Production NO-GO.

### L6.2d.4 — native audit gate (2026-12-20)

Evidence: /tmp/tunnel-l62d4-audit-gate.eyWjXrLE. Static AArch64 launcher compiled with warnings as errors.
Actual sandbox valid/extra writable mount/512 MiB capacity/wrong device
tests passed (0/125/125/125). Kernel NS_GET_USERNS ownership check rejects
user-only namespace (EPERM); environment fallback removed. Executor
requires root-owned executable /usr/local/libexec/tunnel-mount-audit
and non-writable non-symlink ancestors. No host installation performed.
Mandatory entry wiring implemented but installed authority and full
end-to-end gate not yet validated. Audit does not yet attest exact
expected mount set, tmpfs filesystem identity, or per-job inode limit;
independent trust root, native descendant and exec barrier remain open.
Final Python regression 157/157. Production NO-GO.

### L6.2d.4 — launcher authority and mount contract (2026-12-20)

Evidence: /tmp/tunnel-l62d4-contract.LXUILwjL. Required read-only mount presence and uniqueness,
tmpfs identity and inode ceiling verified by seven native contract cases.
Host root maps to overflow UID in unprivileged namespace; sudo requires
password. Root ownership not relaxed. Host-side admit/launch helper
checks path ownership and digest, seals memfd and passes FD to child.
Authority accepts launcher_sha256; manager duplicates and closes FD.
Legacy policy cannot execute protected entry without launcher authority.
Native Bubblewrap/seccomp fixture passed with --perms 0555 --ro-bind-data;
direct /proc/self/fd and --ro-bind-fd failed and are not used.
Path replacement test verifies sealed snapshot, not concurrent host
path admission. Manager lifecycle regression passed. Python 162/162.
Host installation and actual manager sealed-toolchain end-to-end
execution with installed authority remain unverified; helper not wired
to production service. Native descendant and deterministic barrier open.
Production NO-GO.

L6.2d.4 diagnostic manager integration: actual Go and PNPM dependency execution passed with authority-pinned sealed launcher FD, workspace and storage budgets returned to zero. Evidence /tmp/tunnel-l62d4-manager.o7aRpRbF. Host installed admission, concurrent path replacement, historical launcher integration, native descendant and deterministic exec barrier remain open. Production NO-GO.

L6.2d.4 historical sealed launcher: Go/Node/PNPM/Corepack 4/4 actual manager execution passed, storage released. Native fork fixture leader exit and descendant output observed, sandbox exited 0; explicit descendant identity/reaping proof still open. Admission race and deterministic exec barrier remain open. Python 162/162. Evidence /tmp/tunnel-l62d4-historical.b3l42PCE. Production NO-GO.

L6.2d.4: isolated root-owned admission path replacement race passed with open-FD barrier; native sandbox fork fixture verified parent/child executable device+inode, session, start time, live pidfds, exit readiness and procfs disappearance after release. Cooperative native readiness barrier is not a deterministic exec interception for real Go/PNPM; that gate remains open. Python 162/162. Evidence /tmp/tunnel-l62d4-race.t6L0y1qP. Production NO-GO.

L6.2d.4 deterministic exec barrier: test-only ptrace tracer with TRACEEXEC/FORK/VFORK/CLONE and EXITKILL intercepted actual sealed Go and PNPM executable paths at kernel exec stops. Cancellation 2/2 passed, pidfd exit and both budgets zero. No production seccomp or Yama change. Fixture validates path identity, not independent executable digest at stop; tracer wrapper changes process topology. Original daemon crash/cleanup faults not repeated under ptrace. Host trusted installation and independent authority remain open. Evidence /tmp/tunnel-l62d4-exec.eHrK1Ewc. Production NO-GO.

L6.2d.4 final local fault acceptance: Go/PNPM deterministic TRACEEXEC daemon crash and injected wait failure 4/4 passed; stopped executable SHA-256 matched source, PIDFD live/starttime checks and exit verified, quarantine retained budgets until recovery. Prior cancellation 2/2 and six normal integrations retained. Local fault acceptance complete; production gate remains NO-GO: host root-owned launcher installation and independently provisioned authority digest not validated, host launch helper not wired into production, tracer topology and injected cleanup failure are diagnostic only. L6.2d.5 integrated build and later gates remain outstanding. Evidence /tmp/tunnel-l62d4-finalfault.lHhUrFHG.

### L6.2d.5a — Build Mount Contract (2026-12-20, local acceptance)
- Independent build audit mode requires read-only /src, /go, /modules, /proc and root; /work and /tmp share bounded tmpfs, with 256 MiB and 65536 inode limits and nodev/nosuid/noexec. Reject duplicate required mounts, unexpected mounts and incorrect or duplicate devices; require all four allowed character devices.
- Actual Bubblewrap/HardWorkspace and private mount/PID namespace chroot fixtures: 23/23 PASS, including same-topology positive control and three independent missing-flag denials. Historical/dependency fixtures 7/7 PASS; Python regression 162/162 PASS (5.638s). Evidence: /tmp/tunnel-l62d5a-accept.3g26SH3f. Prior L6.2d.4 evidence retained.
- Local mount contract accepted only. Integrated isolated_build.py wiring, sealed input admission, trusted launcher, output verification and cancellation/quarantine remain open. Production NO-GO; FUSE54 and Serialized default unchanged.

### L6.2d.5b — Build Input Admission (2026-12-20, local acceptance closed)

Independent manifest and origin pins bind canonical view inventories and exact topology to three sealed input views. Deterministic interleaving between manager borrow and mount-owner borrow rejects replacement and shutdown before FUSE mount; unresolved injected CleanupPending retains the retired generation reservation across replacement, repeated reap, capacity exhaustion and shutdown until recovery. Global exhaustion uses real shared Budget.reserve leases without changing the limit; admission recovers after release. Local admission 16/16, real FUSE three-view replacement/shutdown and lease release PASS, full Python regression 178/178 (6.008s). Evidence: /tmp/tunnel-l62d5b-closure.fKgIdMBY (SHA256SUMS verified); prior evidence retained. Origin receipts are normalized local inventories, not production authority; cleanup failure is injected, not a kernel unmount failure. Production remains NO-GO; FUSE54 gate and Serialized default / Experimental opt-in unchanged. Next: L6.2d.5c Trusted Launcher/HardWorkspace integration, then offline build/output verification, fault recovery and final regression.

### L6.2d.5c — Trusted Launcher / HardWorkspace integration (2026-12-20, local acceptance closed)

The ARM64 fixture ran the static diagnostic executable through the sealed FUSE views, Trusted Launcher, mount audit, seccomp and HardWorkspace. It verified wrong-digest rejection, caller FD closure, capacity rejection and shutdown cleanup. Injected deferred process and mount cleanup retained both budget reservations across generation replacement and repeated reap. The replacement generation still executed successfully. The fixture also checked workspace unmount retry and verified that a mount target collision leaves the existing directory intact. The executor verifies its owned launcher descriptor and releases it even if input shutdown raises.

Full Python regression passed 178/178 in 5.910s. Verified evidence is in `/tmp/tunnel-l62d5c-closure.A0zxBeha`. Earlier evidence remains available. Cleanup faults were injected. The actual offline Go build and output verification are L6.2d.5d. Production remains NO-GO under the FUSE54 gate. Serialized is the default and Experimental is opt-in.

### L6.2d.5d — Offline Go build and output verification (2026-12-20, deferred; NOT PASS)

The Linux ARM64 runtime target reached real Go compilation inside the network-isolated BuildExecutor using sealed source, Go 1.27.5 and locally staged module views. Compilation hit ENOSPC under the 256 MiB HardWorkspace contract and exited 1 without producing a verified runtime binary. BuildExecutor now supports a trusted output verifier while the workspace is live. The real FUSE diagnostic fixture passed both verifier success and rejection cleanup. Full Python regression passed 178/178. Evidence directory: /tmp/tunnel-l62d5d-offline.8dXMLvOe. Completion requires a build strategy that fits the existing workspace limit and passes runtime binary metadata and SHA-256 verification. Production remains NO-GO.

The cache-miss retry also exited 1 with ENOSPC. Evidence: /tmp/tunnel-l62d5d-cache-miss-retry.Brs2eSHu (5/5 SHA-256 verified). Experimental cache helper, injection and serial compilation changes isolated in /tmp/tunnel-l62d5d-deferred.q5k4VGwV (SHA-256 verified). No workspace limit relaxation. L6.2d.5d remains deferred, not closed or PASS. L6.2d.5e may proceed independently with a small diagnostic build fixture. Production NO-GO.

### L6.2d.5e — Small build fault recovery (2026-12-20, scoped local acceptance)

Real sealed three-view FUSE/Bubblewrap static build probe reached an explicit flushed ACTIVE marker before cancellation or daemon SIGKILL. Both faults rejected output verification, reaped the launcher, released workspace reservations and allowed a replacement generation to verify output. Existing injected process/mount cleanup, cross-generation reservation, workspace unmount retry and target ownership fixtures passed again. Full Python regression 178/178, exit 0. Evidence: /tmp/tunnel-l62d5e-fault.p0zVTdmv and /tmp/tunnel-l62d5e-regression.d1UOeTcC (SHA-256 verified). Initial native-stop barrier attempt failed; evidence retained at /tmp/tunnel-l62d5e-fault.Pgu3ozXS. This is a static diagnostic build, not full offline runtime build acceptance. L6.2d.5d remains deferred; Production NO-GO, FUSE54 unchanged.

### L6.2d — Integrated Build final scoped regression (2026-12-20, OPEN)

Fresh Linux ARM64 private-namespace regression: build mount audit, sealed input FUSE, HardWorkspace, integrated executor and active build fault fixtures all exited 0; Python 178/178 in 5.640s, exit 0. Seven evidence files verified by SHA-256 in /tmp/tunnel-l62d-final.g943ilJ3. Review: independent manifest/origin pins and generation admission; shared /tmp and /work hard quota, read-only inputs/root/proc, restricted devices, trusted launcher descriptor and scoped AArch64 seccomp; pending cleanup retains reservations and replacement generation recovery is tested. Limits: cleanup failures are injected, host writers outside boundary, verifier is trusted and runs before final cleanup (must not publish externally before execute returns), close serializes behind active execution rather than independently cancelling it; scoped diagnostic is not full runtime compilation or production security certification. No new skips or capacity/timeout relaxation. L6.2d.5d DEFERRED, ENOSPC unresolved; L6.2d remains OPEN, Production NO-GO, FUSE54 unchanged, Serialized default and Experimental opt-in.

### L6.2d — Build transaction and shutdown refinement (2026-12-20, scoped acceptance)

BuildExecutor now signals shutdown before waiting for its serialization lock, combines caller cancellation with shutdown, rejects new admission and checks cancellation before verification and after cleanup. Verification prepares a detached trusted result; return occurs after mount/workspace/borrow cleanup. External publication remains caller responsibility; arbitrary verifier side effects cannot be rolled back and a blocking trusted verifier is not forcibly interrupted. Real static build fixture demonstrated prepared result withheld on injected workspace unmount failure, retained reservation and recovery, active shutdown cancellation via flushed ACTIVE barrier, launcher reaping and post-close rejection. Existing integrated and active fault fixtures passed; Python 178/178 in 5.627s. Eight evidence files SHA-256 verified at /tmp/tunnel-l62d-transaction.P9p6gJAe. L6.2d.5d remains DEFERRED; L6.2d OPEN, Production NO-GO, FUSE54 unchanged.

### L6.2d — Shutdown boundary fixtures (2026-12-20, scoped acceptance)

Four additional deterministic cases passed: shutdown during trusted verification (event barrier, prepared result rejected), concurrent admission after shutdown signal (rejected before serialization lock), shutdown with injected workspace unmount failure (reservation and pending entry retained across repeated close), and repeated shutdown after successful recovery (no double release). Existing transaction, integrated build and real active fault fixtures passed; Python 178/178 in 5.694s. Evidence /tmp/tunnel-l62d-boundary.tTOtXOhB, eight SHA-256 entries verified. No executor implementation change required by these cases. Result commit linearization is the final cancellation check; a later shutdown cannot revoke an already committed result. Trusted verifier must cooperate/return; external side effects are not transactional. L6.2d.5d DEFERRED, L6.2d OPEN, Production NO-GO, FUSE54 unchanged.

### L6.2d — Final review inventory (2026-12-21, OPEN)

Historical evidence integrity: all 15 available L6.2d SHA256SUMS manifests, 87 entries verified. Earlier failed native-stop fixture had no original manifest; copied its log and exit code into the new review evidence, without retroactively claiming original integrity. Review snapshot /tmp/tunnel-l62d-review.JKiGApXz includes tracked diff, 122 untracked file hashes (17 generated pyc files excluded from future commit candidates), Python AST parsing and source whitespace checks. Tracked diff check passed. This is inventory/static review plus prior focused contract reviews, not a fresh line-by-line audit of all accumulated Go and Python changes.

Acceptance matrix: L6.2d.5a mount contract, .5b input admission/origin/generation/capacity, .5c trusted launcher and hard workspace, .5e diagnostic fault recovery, transaction and shutdown boundaries PASS in scoped Linux ARM64 fixtures. .5d actual offline runtime build DEFERRED (ENOSPC, no verified runtime binary). Latest Python 178/178; historical hashes establish evidence integrity, not new execution. Trusted verifier side effects/cooperation, injected cleanup faults, host writer boundary and scoped seccomp remain limitations. FUSE54 and other production gates unchanged; Serialized default, Experimental opt-in.

Next roadmap: L6.2e final build provenance acceptance remains gated by unresolved .5d; L6.3 effective config provenance may be proposed independently, then L6.4 artifact binding, L6.5 negative verification and L7 isolated rollback rehearsal. No implied authorization to start or close any stage. L6.2d OPEN, Production NO-GO.

### L6.3a — Effective config provenance initial scoped acceptance (2026-12-21)

Added allowlisted schema-1 EffectiveConfigRecord to runtime startup metadata, canonical JSON and SHA-256; tracks STDIO mode, configured concurrency and initialized-notification policy and their winning sources via existing file/environment lookup and CLI changed flags. Regular YAML is environment-first; explicit profiles override ambient environment; CLI wins; empty effective environment values retain default behavior. Three flavors, default/YAML/env/CLI mode matrix, profile lookup precedence, empty mode, concurrency CLI override, initialization environment, secret omission, stable/changed digest and invalid/implicit multiplexed record fixtures pass. Initial compile error corrected. Runtimeconfig full package passed; runtimecli/runtimeapp compiled (no tests). Evidence /tmp/tunnel-l63a.2SyxqWQi. Record is scoped startup policy, not full config or attestation; profile end-to-end matrix, runtime consumer binding, broader repository regression and complete negative matrix remain pending. L6.3 OPEN; L6.2d.5d DEFERRED, L6.2d OPEN, Production NO-GO.

### L6.3b — Effective config authority (2026-12-21, scoped local acceptance)

Loader-owned private digest binds canonical schema-1 policy record to the selected flavor and winning source labels; VerifyEffectiveConfig rejects noncanonical bytes (including duplicates) and a digest mismatch. Full and runtime Fx assembly validate the copied MCP policy values against the loader-owned pin; runtime-cloudflared also validates its own flavor. Legacy zero-record programmatic configs remain supported without an authority claim. This is a cooperative in-process boundary, not cryptographic attestation against code with full process access or custom Fx overrides. Caller must not concurrently mutate config during copy; trusted programmatic callers can construct unprovenanced configs. The observer is detached from the returned effective lookup after record preparation, avoiding retained mutable source state. Effective config remains limited to mode, configured concurrency and initialization notification, not credentials, bindings or complete runtime state. Flavor-specific pins intentionally differ; shared config parity fixtures validate each authority and compare the normalized policy and all other shared metadata.

Three flavors x named/file profile matrix, profile overrides ambient and CLI overrides profile, exact canonical validation, source forgery, digest mismatch, record removal, consumer drift and full/runtime/cloudflared Fx negative cases passed. Targeted package regression exit 0. Evidence /tmp/tunnel-l63b.L7edkdAo (SHA256SUMS). Race x3 completed exit 0 (RACE-SHA256SUMS verified); complete Go repository regression completed under execution efee47ab-4939-4b1d-8c95-362f93762b25, overall exit 0, 61 passing packages and 8 packages with no test files, zero failing packages; E2E package passed in 52.146s. REGRESSION-SHA256SUMS 4/4 verified, specialist evidence 12/12 verified, race evidence 2/2 verified (race entries overlap). Eight archived source snapshots matched the current files; tracked diff check passed. No new skips or timeout changes. Full repository race was not run in this round. The config authority only binds the three allowlisted MCP policy fields and flavor/source labels; unprovenanced programmatic configs and trusted Fx overrides remain outside this guarantee. L6.3b scoped local acceptance complete; further external provenance/publication binding remains L6.3/L6.4. L6.3 OPEN, L6.2d.5d DEFERRED, L6.2d OPEN, Production NO-GO; FUSE54 unchanged.

### L6.3c — Effective config evidence export (2026-12-21, scoped local acceptance)

All three client flavors support explicit `run --effective-config` with the normal run configuration flags and source precedence. The existing loader runs once; export returns before Fx construction, listeners, child process or cloudflared startup. Full-client enabled embedded stubs are rejected because a process-owned endpoint cannot be represented by a no-start diagnostic. No new root command or environment setting. Output is one JSON line containing `record` (canonical schema-1 allowlisted JSON) and `sha256` (loader-owned digest of exactly the record bytes). Export checks loader pin, actual MCP policy fields and exact flavor; legacy unprovenanced configs, forged labels, changed consumer values and digest mismatch fail without emitting JSON. The digest in the envelope is integrity evidence, not an external signature or independent trust anchor. No raw config, credentials, target identifiers, paths or command arguments included. Loader/authority/writer errors in export mode are generic, while ordinary CLI parse errors before dispatch remain existing behavior; a failing writer may leave partial bytes and consumers must require successful exit plus exact verification. Full configuration validation is still required; not a live-process measurement.

Specialist execution 85b9c4c6-f549-4e74-869f-ade9a138d833 exit 0, five passing packages (runtimeconfig, runtimecli, full/runtime/runtime-cloudflared command tests). Fixtures verify stable output, digest recomputation, redaction, no launch with nonexistent command, invalid config zero output, flavor mismatch, missing authority, source and consumer tampering, short/error writer and full embedded stub rejection. Flag surface tests updated only for the explicit diagnostic flag. Evidence /tmp/tunnel-l63c.sUdw8Ybi (SHA256SUMS verified); Race detector x3 passed all five specialist packages (race-exit 0); complete Go repository regression finished under execution 0282d7c7-4ed9-42b1-9532-51effcfb4a9c, getExecution completed exit 0, full-exit 0, 62 passing packages, 7 packages with no test files, zero failing packages; E2E passed in 54.056s. REGRESSION-SHA256SUMS 4/4 and specialist SHA256SUMS 13/13 verified (manifest SHA-256 respectively 644beb127921922d819b899231b646e6403b6d01223b973b1f0f1a2a4f785a19 and 227ed917ec7d8dda9201941542e4b8ce799a2bd3b43b988e7896a4c3af55b1e3). All 11 live source files matched their recorded snapshots; scoped Git diff review (including new untracked evidence export files) and git diff --check found no blocking issue. No failed tests requiring correction, duplicate regression launch, timeout increase or new skips. Full repository race was not run in this round. L6.3c scoped local acceptance complete; external provenance/publication binding and live-state attestation are outside this scope. L6.3 OPEN; L6.2d.5d DEFERRED; L6.2d OPEN; Production NO-GO; FUSE54 unchanged.

### L6.3d — Effective config evidence binding (2026-12-21, scoped local acceptance)

The existing roadmap reserves complete runtime artifact provenance (source/build/config, archive checksums and SBOM) for L6.4. This independent L6.3d adds an opt-in Go trusted-collector and external-verifier API in pkg/runtimeconfig, without changing the three CLI surfaces, live service startup, config precedence, or existing build/release tooling. A canonical schema-1 signed record binds the loader-authoritative redacted config bytes and SHA-256, exact flavor, externally pinned build_provenance.py schema-1 record SHA-256 (matching source digest shape and target/flavor), actual nonempty streamed binary SHA-256, and fresh 256-bit verifier challenge. Domain-separated Ed25519 signatures cover those canonical bytes; verifier obtains public key, all three expected digests, flavor and challenge independently, rejects noncanonical binding bytes, mismatches, wrong signer, modified artifact/build bytes and malformed input. The one-shot verifier serializes successful acceptance; invalid attempts do not consume it; duplicate and concurrent replay for one instance fail, old signatures fail for a fresh challenge. No production key provisioning, signer service, CLI signing flags or deployment changes. The signing API is a trusted collector boundary, not an arbitrary signing service; externally authenticated/fully verified build record and immutable binary snapshot must be supplied by the caller. It does not itself establish the source/build record origin, authenticate artifact execution, or protect a mutable pathname after verification. Fresh challenges must be tracked by the external caller across verifier instances/restarts; no persistent replay store, certificate/key distribution or release attestation. Signature and digests are not substitutes for L6.4. No raw configuration or build paths are included in signed evidence.

Specialist deterministic fixture execution exit 0: 52 passing test/subtest entries across three flavors, fixed test-only keys and challenges, wrong independent pins, source forgery/consumer drift/missing authority, canonical envelope negatives, replacement signer/bytes, challenge rebinding, old/same/concurrent replay, reader failure, wrong target and missing trust inputs. Evidence /tmp/tunnel-l63d.6cMH9IVV, SHA256SUMS 4/4 checked. Actual locally built three-flavor binary/CLI export and binding smoke with synthetic independently pinned build records and test-only signer completed under 75aab6ba-f68e-437a-8032-8106a717df48, getExecution exit 0, E2E 18.444s (full/runtime/runtime-cloudflared all PASS), ARTIFACT-SHA256SUMS 3/3 verified. This is actual local binary byte verification, not a sealed offline build or authenticated origin receipt. Race x3 passed all five specialist packages, race-exit 0; complete Go repository regression completed under 71241b50-eec1-4279-bf01-aed004215468, getExecution completed exit 0, full-exit 0, 62 passing packages, 7 packages with no test files, zero failing packages; complete E2E 41.072s. REGRESSION-SHA256SUMS 4/4, specialist SHA256SUMS 4/4 and ARTIFACT-SHA256SUMS 3/3 verified; manifest SHA-256 respectively c9501bf826155762ce20ed53a4a567bc22e15e09f7e951cce11da6345180dc07, bdfb18f71c2ea54070b91f53a52e9b5e11f835df41a77f3cd051214386eacaed and 54e3d2beb6bee30393402f1d2ac5b7bc6819afee92208b6b57c847ef5788bb15. All three live source files match archived snapshots. Scoped tracked/untracked diff and security contract review found no blocking issue; git diff --check and formatting checks passed. No actual failed test required repair, no duplicate launch, timeout increase or new skip. Race testing was scoped to five packages, not the full repository. L6.3d scoped local API and fixture acceptance complete. Full build-record semantic/authenticity verification remains a caller prerequisite, not a new resolver; acceptance of an independently pinned build record does not authenticate its origin. Replay prevention is per verifier instance with externally fresh challenges; no persisted global replay guarantee. No L6.4, L6.3 or production closure; L6.2d.5d DEFERRED; L6.2d OPEN; Production NO-GO; FUSE54 unchanged; Serialized default and Experimental opt-in unchanged.

### L6.3e — Effective config final integrated acceptance (2026-12-21, scoped regression accepted; L6.3 OPEN)

Integrated real loader and named/file profile resolution, full adapter and all three real Fx consumer assemblies (populated MCP config, no app.Start), canonical diagnostic writer, loader pin validation, signed binding and external verifier. Independent expected policy fields and source labels are asserted before export; the verified record and exact config bytes match the signed binding. Three flavors x two effective profile policies x two synthetic artifact/build variants x two deterministic challenge values = 24 valid scenarios. All 552 off-diagonal signed-response/build/binary substitutions rejected against independently pinned expectation; invalid attempts do not consume acceptance, all 24 matching responses accepted, all 24 same-instance replays rejected; 24 consumer-drift and 24 source-forgery signing attempts rejected. Challenges are deliberately reused only across fixture rows to isolate single-axis mismatches, not a production practice. A differently named profile with identical effective values/source labels has the same canonical digest by design; profile name/path/credential identity is outside the allowlist. No production implementation or precedence change in this round.

Real locally built full/runtime/runtime-cloudflared executable matrix uses six profile CLI exports (named experimental / file serialized), compares exact bytes to loader record, hashes actual binary streams and verifies signed fixture binding. Six matching responses passed, 30 cross-context genuine signed responses rejected, 24 genuine-signature wrong-flavor binary substitutions rejected. Build records and signer remain synthetic independently pinned test fixtures, not authenticated build origin or an executable-process attestation. Prior standalone source/runtime authority, canonical export, malformed signature, concurrent replay and E2E coverage retained.

Acceptance matrix: L6.3a defaults/YAML/environment/CLI and empty-value policy PASS (retained specialist coverage); L6.3b named/file profile precedence, actual Fx consumer copy and authority PASS; L6.3c exact canonical export, redaction, no-start diagnostic and writer/authority negatives PASS; L6.3d independent config/build/binary pins, signature, challenge and replay protections PASS; L6.3e 24-context combinatorial exchange and six real executable/profile scenarios PASS. Historical L6.3a-d evidence: 9 SHA256SUMS-family manifests, 57/57 listed entries verified (overlapping entries counted per manifest), all existing evidence retained; original source snapshots are historical, not assumed identical to later revisions. Evidence /tmp/tunnel-l63e.bPwHOytf, history.log/history-exit and SHA256SUMS 8/8 checked. Specialist execution f27d0b01-b7b3-484a-9a0b-5755d3bdf8a5 completed exit 0, seven packages passed including actual E2E 7.409s. Race x3 of seven packages (app, config, runtimeconfig, runtimecli and three command packages) passed, race-exit 0. Complete Go regression completed under f5928364-c1bf-406b-bbf7-0bffc10eac24, getExecution status completed exit 0, full-exit 0, 62 passing packages, 7 packages with no test files, zero failing packages; complete E2E 42.247s. REGRESSION-SHA256SUMS 4/4 and specialist SHA256SUMS 8/8 reverified (manifest SHA-256 respectively b3e4a78283f8f8e7c47c473152aa776594d48f90d717fab6ae95d3a364b07a90 and 8d080f48593ab0c0c443bced7bcf1504a57bf680e2eecf1b66fb319062eb21a6). All historical manifests reverified again (57/57 entries, history-final.log protected by HISTORY-FINAL-SHA256SUMS 1/1); both current test sources match archived snapshots. Scoped tracked/untracked diff, formatting and git diff --check passed; no actual failed test required repair, duplicate launch, timeout increase or new skip. Full repository race was not run in this round. L6.3e scoped integrated regression evidence accepted, overall L6.3 remains OPEN pending explicit stage decision and outstanding trust boundaries. No authenticated source/build receipt, production signing/key lifecycle, persistent replay store, live attestation, archive/SBOM or release binding acceptance. No early L6.3 closure; L6.2d.5d DEFERRED, L6.2d OPEN, Production NO-GO, FUSE54 unchanged, Serialized default/Experimental opt-in unchanged.

Final acceptance matrix (local scoped, not production):
- L6.3a effective source resolution, serialized default, explicit experimental opt-in: PASS.
- L6.3b three-flavor named/file profile and CLI override, runtime consumer authority, digest/source negative fixtures: PASS.
- L6.3c exact canonical redacted diagnostic record, no runtime start, writer and authority failure: PASS.
- L6.3d pinned config/build/artifact digest, trusted Ed25519 signature, replacement and challenge replay rejection: PASS.
- L6.3e real loader/Fx consumer/writer/signer/verifier chain, 24/24 valid fixture exchanges, 552/552 cross-context rejects, 24/24 replay rejects, 48/48 drift/forgery rejects; real executable/profile 6/6 valid, 30/30 signed swap rejects, 24/24 wrong binary rejects: PASS.
- Seven-package specialist and race x3, complete Go regression, current and historical evidence verification: PASS.
- Outstanding boundary: profile identity and secrets/full config excluded from redacted digest; equivalent policy/source labels intentionally share digest. Trusted caller must authenticate build record and immutable binary input independently; no production key lifecycle, persistent cross-process replay state, active-process attestation or release/archive/SBOM binding. Existing parser error behavior before diagnostic dispatch, partial writer output and trusted Fx override/unprovenanced programmatic config boundaries remain. Full repo race, sealed offline build/ENOSPC, production deployment and L7 rollback are not accepted by this matrix. L6.4 artifact provenance and L6.5 broader negative verification remain open; do not start publication or equate scoped tests with production approval.

### L6.4a — Runtime artifact identity (2026-12-21, scoped regression accepted; OPEN)

New pkg/artifactprovenance verifier reconstructs canonical schema-1 identity from complete bounded binary snapshot, SHA-256, byte size, exact target/flavor, independently verified source/build record pins, source HEAD/dirty state, effective-config digest and selected Go build metadata (static debug/buildinfo, not execution). Source/build records remain the canonical Python provenance pipeline's responsibility; no second source or config resolver. Check schema/source link, offline-go-v1 environment policy, flags, toolchain and lock digest shapes, selected actual Go version/module/target/OS/arch/CGO/compiler/build mode/trimpath/architecture level, reject VCS metadata, duplicate build settings and race/sanitizer flags. Same immutable bytes feed hash, metadata and existing L6.3d signature/challenge verifier. Artifact snapshot bounded to 256 MiB, source manifest 32 MiB, build record 1 MiB and signed/record envelope 16 KiB; caller must provide immutable byte slices and independently trusted pins/key, no mutable-path or live execution claim. Capture returns canonical bytes only after verification; Verify independently pins record digest and compares exact reconstruction. One-shot signature acceptance reused from L6.3d, externally fresh challenge across instances. Identity deliberately excludes signature/challenge so a fresh challenge for identical bytes and policy remains stable; distinct binary bytes or source/build/config pins distinguish identities, a byte-identical reproducible rebuild is not a distinct artifact. No source/build authenticity, full build closure, actual linker command proof, archive/SBOM or publication authority implied. Source/build semantic/canonical verification remains mandatory caller prerequisite. Record contains no raw secrets or command args.

Metadata-policy deterministic unit matrix and existing six Python Build Provenance tests passed. Local integration driver scripts/runtime_artifact_identity_fixture.py reuses source_provenance.capture/verify_manifest, build_provenance.identity/verify_record/verify_binary_metadata/verify_version_output and offline-go-v1 environment for three local host builds plus same-command runtime rebuild, then scripts/runtimeartifactfixture exercises actual binary bytes, diagnostic output, signed config evidence, cross-flavor repinned binary rejection, canonical record and replay negatives, byte-variant identity and actual rebuild identity. Fixture key and pins local, not release attestation; not sealed offline build, no production modifications. Evidence /tmp/tunnel-l64a.kTdgiyIi: 128 Go unit test/subtest PASS entries, six existing Python build provenance tests PASS. Actual Linux ARM64 fixture execution 0e7bc021-0ac2-46cb-b744-22066a4d8166 completed exit 0 with 57 PASS rows: three actual flavor builds and same-command runtime rebuild using existing verified canonical source/build records, static Go metadata and native version checks, actual CLI diagnostic equality, 6 actual cross-flavor byte replacements and 6 repinned/re-signed wrong-target metadata rejections, record/pin/replay/source/build/byte-variant negatives. Identical runtime rebuild bytes and identity verified; variant with distinct bytes (synthetic appended byte, not a real alternate build) differs and old record rejected. Source inventory verified unchanged before/after local builds and verification; final documentation changes occur after that snapshot. SHA256SUMS 41/41 verified including all binary files, metadata, version output, exact source/build/record/signed config/diagnostic bytes, commands, logs/exits and four new source snapshots; manifest SHA-256 7fd3da48d432cf6b104721e3935df9c9df8de7525e1205b1addc1b09519f4c38. Race x3 of artifactprovenance/runtimeconfig/runtimecli passed, race-exit 0; complete Go repository regression completed under edc3371d-9fc7-4939-bbbc-fc193412c2f7, getExecution completed exit 0, full-exit 0, 63 passing packages, 8 packages with no test files, zero failing packages; complete E2E 40.126s. REGRESSION-SHA256SUMS 4/4 and original SHA256SUMS 41/41 reverified (regression manifest SHA-256 ea85b57b602deaa4c63540552165516cc8012aca50e4025a5857bc19cf47edcb). All four live implementation/fixture sources match archived snapshots; scoped tracked/untracked diff, gofmt and git diff --check passed. No actual failed test required repair, duplicate launch, increased timeout or new skip. Full repository race not run. Independently rechecked all three exact canonical record bytes, source HEAD/dirty flag, source/build/binary/config SHA-256 links and signed/diagnostic config equality; actual runtime and runtime-rebuild binary and canonical record bytes identical. Artifact record SHA-256: full a5340016dd1f25d2a7d1a6dd0dd330f5a969b609687074bdc782e7227eb35c0e; runtime (and identical rebuild) 201edea9536e7c94cfe9c182861f976c1013b4e1ee93b4666882b1b6b4365f3c; runtime-cloudflared 09740bf4d273d1254eab1fb889c08a21d270f24c6d735574fb2b291884591b61. All records explicitly source_dirty=true; no release-source claim. Scoped local artifact verification and regression matrix PASS. Keep L6.4a OPEN as requested; not closure of L6.4 or permission to publish. Future archive identity/checksum, archive contents and embedded/downloadable SBOM binding remain L6.4; L6.5 broader negative verification and L7 rollback remain outstanding. L6.4a OPEN, L6.4 OPEN, L6.3 OPEN, L6.2d.5d DEFERRED, L6.2d OPEN, Production NO-GO; FUSE54 unchanged, Serialized default/Experimental opt-in unchanged.

### L6.4b — Archive identity and contents verification (2026-12-21, scoped regression accepted; OPEN)

Opt-in scripts/archive_provenance.py layers archive identity onto existing release packaging/verification without changing production scripts, release workflow, or L6.4a record. Independent pins bind exact immutable ZIP bytes, exact verified L6.4a canonical artifact record, and separately approved canonical pre-package inventory (root names, sizes, modes, SHA-256 including external SPDX sidecar). Reconstruct sorted schema-1 archive record with archive SHA-256/size/name/flavor, artifact-record SHA-256, approved inventory SHA-256, binary name/digest and observed member rows; compare exact canonical bytes plus separately pinned manifest digest. Binary name, platform extension, release sidecar stem, required full/runtime/cloudflared membership match existing release allowlist; expected binary digest/size/executable mode must match verified artifact. Verify each member by streaming decompressed bytes and CRC via zipfile without extraction, reject missing/unexpected, duplicate/case alias, unsafe/NUL/Windows/nested paths, symlink/directory/special/non-explicit regular modes, unsupported encoding, size/mode/digest replacement, corrupt local header and malformed ZIP. Existing 1 GiB archive/total uncompressed, 512 MiB member, 64 MiB SBOM bounds retained; immutable byte snapshot is supplied by caller, no claim of general ZIP parser hardening, extraction safety of arbitrary third-party tools, total process RSS bound, or adversarial staging path immutability. ZIP encoding is not required to be canonical; differently encoded archives with same approved member bytes remain distinguishable by exact archive hash. Artifact record and inventory canonical/semantic authenticity and pin provenance are caller prerequisites, not signatures. Existing release verifier remains separate mandatory acceptance; this verifier binds sidecar bytes but does not establish SPDX completeness, license correctness or authentic companion/SBOM identity (L6.4c).

Unit fixture 3 methods PASS including 9 flavor/platform cases, 42 repinned ZIP mutation cases (14 per flavor), independent pin/record encoding/authority/local-header negatives. Actual legacy packager and release verifier used with the three previously verified L6.4a Linux ARM64 binaries and test-only SPDX/companion payload; full/runtime/runtime-cloudflared canonical identities, same-payload repack distinction, old-manifest rejection and actual wrong-flavor binary replacement all PASS (20 PASS log rows including historical pin and final suite). Initial fixture attempt failed due mutating original ZipInfo compression before reading (CRC failure), fixed by reading first and copying metadata; failed attempt retained /tmp/tunnel-l64b.gm04WxqI (initial SHA256SUMS 20/20 verified). Successful execution 69dfd605-dbef-4f0c-9a1a-a4c0dc74d6e1 completed exit 0, evidence /tmp/tunnel-l64b.e3UsxmYI; SHA256SUMS 54/54 verified including actual ZIPs, repacks, staged inputs, manifests, logs and 3 source snapshots; manifest sha256 4a4807287fafe12c11da15d41c8f6ab44f6a97bf48656f65cacecade6d10be1f. L6.4a historical manifest pinned and 41/41 entries verified. Existing release_archive_sbom_test.sh exit 0. Unfiltered Python discovery on pyenv 3.11 failed importing standalone image_contract_smoke_test.py (no zstandard); system 3.10 has zstandard but lacks existing hashlib.file_digest (29 errors); both failed logs/manifests retained. Image CLI is not a unittest module and requires image tarball; import verified on system Python, no image smoke execution claimed. Explicit complete unittest module list on pyenv 3.11 (all actual tests, no test removed/skipped) 181/181 PASS, exit 0, 6.120s. Sequential full Go regression completed under 531aadb0-6428-44c2-85c2-e40b601ac97b, getExecution completed exit 0, go-acceptance-exit 0, 63 passing packages, 8 packages with no test files, zero failing packages; complete E2E 42.806s. REGRESSION-ACCEPTANCE-SHA256SUMS 8/8 verified (manifest SHA-256 3191e96e523a9cc89c6776e1aeca00c7defbb1c183aef96c2ac82c13b5c95396); both failed-discovery manifests (REGRESSION-SHA256SUMS 4/4 and REGRESSION-FINAL-SHA256SUMS 4/4), initial failed fixture manifest 20/20 and successful fixture manifest 54/54 reverified, original failed exit codes retained. Three current source files match recorded snapshots; scoped tracked/untracked diff and git diff --check passed. No actual regression failure remains within unittest/Go scope; standalone image CLI image-smoke not executed. No duplicate regression launch. Final independent reconstruction uses previously pinned L6.4a and L6.4b manifests, exact original/repack records and approved inventory pins: 3/3 original ZIP and 3/3 repack identities verified, 3/3 old manifest rejection; final-identity-review.log linked by FINAL-IDENTITY-SHA256SUMS 1/1 verified. Canonical archive manifest SHA-256 full 42d08bffe2808e94fd69913f1893529c9c7cb2d8b57827ccea28992350ff91c6, runtime a687275cbc94018a10775d632ab8fbc07686475352c202060f6a317d6ae2c780, runtime-cloudflared 35316617b976e77ca02782fc3e90198a37f84adb86f7370a05e3f219086981e1. Scoped local archive verification and regression matrix PASS; L6.4b remains OPEN as requested. SBOM semantic and authentic companion/license provenance remain outside this acceptance. No release publication, no installing dependencies, no timeout/skip change. L6.4b OPEN, L6.4a OPEN, L6.4 OPEN, L6.3 OPEN, L6.2d.5d DEFERRED, L6.2d OPEN, Production NO-GO; FUSE54 unchanged, Serialized default/Experimental opt-in unchanged.

### L6.4c — SBOM identity and provenance binding (2026-12-21, scoped final regression accepted; OPEN)

New opt-in scripts/sbom_provenance.py reuses L6.4b exact canonical archive verification against independently pinned L6.4a artifact record, approved inventory and actual immutable ZIP. Independently pin downloadable SPDX name and raw SHA-256; compare exact embedded bytes and digest; parse SPDX 2.3 release-leaf file inventory with duplicate JSON-key rejection, strict canonical root names, exact payload coverage excluding the embedded SBOM itself, unique file names and SPDX IDs, exact documentDescribes file-ID coverage, exactly one SHA256 and optional unique SHA1 (actual member bytes rechecked; SHA1 only compatibility, not trust anchor). No extraction. Canonical schema-1 SBOM identity binds archive/manifest/artifact/inventory and raw sidecar digests, actual binary digest, sorted verified file checksums/IDs, LICENSE/NOTICE/platform license-report digest and independent license-report pin. Full/runtime-cloudflared require independent companion binary and companion manifest pins; narrow runtime rejects any companion expectation. Exact reconstruction plus independently pinned SBOM identity digest is required by verify(). Reuse prior size limits and immutable bytes. No changes to existing generation, verifier, packaging or release scripts. Leaf file inventory only, not multi-platform baseline package coverage, SPDX full semantic/relationship validation, license correctness or independently authenticated companion binary origin. Source/build/record and expected pin authentication, approved license report generation and companion origin remain caller prerequisites; raw digest is not an external trust anchor.

Unit: four unittest methods PASS, 9 flavor/platform matrix cases and 48 semantic mutation cases (16 per flavor) with candidate SPDX/ZIP/inventory/manifest pins recomputed; missing/unexpected/duplicate file entry, duplicated SPDX ID/checksum, missing SHA256, SHA256/SHA1 mismatch, unsafe name, documentDescribes omissions/extras/duplicates and wrong flavor/version, plus independent pin, canonical identity and sidecar replacement negatives. Duplicate JSON keys are rejected by existing unique_object parser; duplicate file/ID/checksum cases tested independently. Actual fixture execution d108c367-271a-4213-b260-cdb832d58264 completed exit 0, 35 PASS rows. Reverified all 54 historical L6.4b evidence entries, bound three original archives; generated platform license reports from checked-in base/companion reports using existing builder twice (identical), existing SPDX file augmenter twice (identical, SHA1/SHA256), packaged all three actual local runtime binaries using existing verified release packager; new/historical sidecar replacement, old identity, license and companion pin negatives passed. Checked-in actual Cloudflared manifest copies equal and no-fetch build_cloudflared.sh --describe passed; packaged companion remains the explicit L6.4b test stub and test-only manifest, not actual pinned distribution binary. SPDX seed is file-inventory fixture, no Syft package scan or release attestation. Evidence /tmp/tunnel-l64c.V9y5mfer, SHA256SUMS 66/66 verified (manifest SHA-256 0e2f6e4cca47df942d72c70a2d8fd45f154928c63eaa9be97b3982c7afd95a42), includes historical links, actual ZIPs, SPDX generated/repeated, license input/output, checked-in companion describe, manifests, logs and 3 source snapshots. Independently reconstructed all three new canonical identities from pinned evidence. Existing artifact_license_report_test.sh and release_archive_sbom_test.sh exit 0; full actual unittest module list (same prior scope, standalone image CLI not a unittest) 185/185 PASS 6.357s. Sequential full Go regression a14e0eef-4016-44cf-a087-2ecb029b095c confirmed nonblocking completed exit 0, 63 tested packages OK (including e2e 43.477s), 8 packages without tests; no re-launch. Historical REGRESSION-SHA256SUMS 9/9 verified (manifest SHA-256 8a0268d9882411efe4e609977da37a40d3f0f450cf110855c656c891e4cfcd01). Final review identified a weak duplicate-JSON-key test (empty expected inventory could yield unrelated ValueError); strengthened only scripts/sbom_provenance_test.py, leaving both implementation/actual fixture source snapshots byte-identical. Across all three flavors, valid inventory and capture controls pass; 9 duplicate-key mutations (document version, file name, nested checksum value) decode identically under ordinary last-key-wins JSON. Each direct parser call rejects exactly duplicate JSON key, and each fully re-pinned ZIP/inventory/manifest passes L6.4b verify before L6.4c rejects exactly duplicate JSON key. Isolated test 1/1 PASS (0.033s), all L6.4c unit methods 4/4 PASS (0.185s), complete existing Python unittest scope 185/185 PASS (6.411s) after test-only change; prior Go and shell results remain applicable, not duplicated. Final evidence /tmp/tunnel-l64c-final.MoRb2NTs: SHA256SUMS 8/8 (e436608dfdaeefb2af0e6b054bb8d4a06179de7ff037f832e4a77aca123acb3e), FINAL-SHA256SUMS 4/4 (8d44e5725ccc432c8a297ced0d19a8df7731059fbb8b909730f59f01726c05b0), includes independent historical manifest checks, reconstruction of 3 real archive identities (6/4/6 payload entries), Git review and test snapshot. Original 66-entry evidence unchanged. Final scoped Git diff review includes the three untracked L6.4c sources and existing prepare_sbom_source_test.py legacy-path isolation; tracked diff and untracked L6.4c whitespace checks pass. No commit, push, production change or expanded release trust claim. No image smoke, source acquisition, authentic companion build, Syft generation, or production release acceptance. L6.4c OPEN, L6.4b OPEN, L6.4a OPEN, L6.4 OPEN, L6.3 OPEN, L6.2d.5d DEFERRED, L6.2d OPEN, Production NO-GO; FUSE54 unchanged, Serialized default/Experimental opt-in unchanged.

### L6.4d — Integrated artifact provenance acceptance (2026-12-21, scoped final regression accepted; OPEN)

ROADMAP L6.4 scope: bind each runtime flavor to source/build/config, binary SHA-256, archive manifest/inventory, embedded/downloadable SBOM and license/companion evidence; distinguish rebuild identity; no release publication. New opt-in scripts/integrated_artifact_provenance.py uses frozen expectation and immutable input bytes, independently approved digest pins, key and challenge, canonical L6.4a record cross-links, exact L6.4c verify (which reconstructs L6.4b archive and actual member contents) and a bounded length-framed stdin bridge scripts/integratedartifactverify to the actual Go artifactprovenance.Verify / runtimeconfig signed config verifier (static Go metadata, no offered binary execution or path reopen). Caller supplies independently trusted helper executable; no second resolver, no production launch/build/release path changes. Per-exchange canonical schema-1 record binds flavor, source/build/config/binary/artifact/archive/manifest/inventory/SBOM/identity digests, verified license/companion evidence, challenge, collector key digest and signed config digest. Verify requires independent record pin and exact reconstruction. Replay admission guarded by one lock; downstream checks and record comparison precede Go verification, accepted only after all gates; invalid attempts do not consume the exchange. Fresh challenge changes exchange identity, not stable L6.4a identity; external allocation/freshness across instances/processes remains mandatory (not durable replay database). Source/build semantic reconstruction and pin origin are caller prerequisites, not independently authenticated by the bridge; trusted helper/key and immutable inputs remain caller responsibility. No claim of live runtime attestation, sealed build, authentic companion acquisition, Syft package completeness, license correctness, external release authority or L7 rollback.

Local fixture execution bc9aae4f-957c-4dd2-9017-c00cab1483dc exit 0; helper and fixture signer build exit 0; Go length-frame tests PASS (boundary, truncated, invalid header). 126 PASS log rows (includes historical manifest/input snapshots) with all three original real Linux ARM64 binaries and archive leaves, 9 individual evidence replacement types per flavor, 6 directed full-chain and 6 directed signed-config cross-flavor replacements, independent pins, flavor, license/companion pin, canonical exchange, wrong collector key, late failure/retry, repeated/concurrent single acceptance, cross-challenge replay. Actual new runtime build with existing source/build capture and verify, no-fetch host environment, static metadata/version verification and unchanged source snapshot. Original and alternate binaries are byte-identical (SHA-256 1ac7cb5f735577c5ff40d7976d3ec0c188f049da3d60f09abd129510f1c11b67) but distinct source/build pins (original build 75666deb22d16a255b066c9f5f77eda8f4896894233778491b83f6e90223b21a, alternate build 051c6c1fc03a53337a5767f27e697a8b2bbf494c0f644295fd9f4d3d0dee760b). Alternate original packager/license/augmenter outputs and separately generated local fixture signature accepted; cross-build signed evidence/whole chain/build replacement rejected in both directions, old exchange record rejected. This is a different source/build record, not distinct executable bytes. Supplementary actual historical L6.4b versus L6.4c archive-only fixture adds 85 PASS rows (includes snapshots), all 3 flavors same artifact but distinct archive/SBOM exchange, both directions full leaf and downloadable SBOM replacements and old/new exchange record mismatch. Isolated fixture instances deliberately repeat recorded challenge only to isolate leaf checks; real callers must allocate fresh challenges. Supplementary fixture source added after alternate build snapshot; preserved separately. Companion remains explicit stub, local fixture key, leaf-only SPDX and dirty source. No additional production authority.

Evidence /tmp/tunnel-l64d.HrWkmj66: SHA256SUMS 44/44 (f503cedfb1b77201988c2fb8f537fb984d96de1987cffb6962b66db287301e6f); ARCHIVE-ONLY-SHA256SUMS 15/15 (ff8285e42bfa8ac5468babc6789091694dc882754f8210985a4f316f5a85641d); REVIEW-SHA256SUMS 4/4 (6b523e9697a5a7b11908cbcf79ebe6915c35d23c1a6d63f6b3df041b2e53520a). All 12 historical L6.4a/b/c manifests including earlier failed L6.4b evidence verified, 223/223 entries. Scoped Git tracked diff and six new untracked source whitespace checks, gofmt, implementation and fixture snapshots exact matches. Existing full Python unittest scope 185/185 PASS 6.166s, existing license and archive shell regressions exit 0; targeted race x3 artifactprovenance/runtimeconfig/runtimecli/integratedartifactverify PASS. Sequential full Go regression c5ea854a-0a78-49be-9bd0-807cf6a8d28f confirmed nonblocking completed exit 0 without replay/relaunch: 64 passing tested packages, 9 packages without tests, zero failures; E2E 47.350s. REGRESSION-SHA256SUMS 11/11 (cc65019ea452e90234c017afa912fe4f98a8433212fa941a450971f18c623dc3), FINAL-SHA256SUMS 5/5 (965265e26fe43718867b7b3f391794c84a90e563f41d883aa49e7cf624d899d3); all 79 current manifest entries verified, all recorded exits 0. No actual regression failures required repair. Scoped local acceptance PASS, OPEN by design. No test timeout increase, new skip, commit, push, service or release change. L6.4d OPEN, L6.4c OPEN, L6.4b OPEN, L6.4a OPEN, L6.4 OPEN, L6.3 OPEN, L6.2d.5d DEFERRED, L6.2d OPEN, Production NO-GO; FUSE54 unchanged, Serialized default/Experimental opt-in unchanged.

### L6.5a — Negative verification, integrated authority and helper boundary (2026-12-21, scoped regression accepted; OPEN)

ROADMAP L6.5 inventory: L6.1 exact canonical source reconstruction, raw/index/HEAD/dirty and missing-input negatives exist (double-pass is not hostile ABA/atomic snapshot proof). L6.2a environment/toolchain/flags/metadata/version, L6.2b selected module graph/namespace/cache ZIP and h1, L6.2c generated UI/CAS/index/asset negatives exist; full dependency graph, Node patch mismatch, full Node closure and external SRI remain. L6.2d admission/generation/receipt/capacity/mount/containment/transaction/shutdown/fault recovery scope retained, no rerun of deferred L6.2d.5d real offline runtime build (ENOSPC). L6.3a-e precedence/redaction/consumer/signed config/challenge/cross-context negatives exist. L6.4a-d static binary metadata, across flavor/build, archive inventory and SPDX duplicate/replace/re-pin, license/companion pins, canonical record and local single acceptance exist. Gap selected for L6.5a: independently re-pinned ambiguous source/build encoding and internal lock/dirty/exclusion contradictions, transport header grammar, and helper mutable path/copy/fail-closed boundary. Prior trusted-helper and source/build semantic approval assumptions were explicit; prior acceptance tests demonstrate why those prerequisites matter, not a production exploit claim.

Implemented L6.5a in scripts/integrated_artifact_provenance.py: exact canonical source/build encoding using existing source_provenance.verify_manifest plus unique_object, strict observed schema/effective string and allowlisted environment keys, source/build digest cross-link and tracked go.mod/go.sum inventory SHA links, missing lock and dirty=false/untracked or contradictory exclusions rejected. Not a second source inventory/build resolver; independent external Git/build reconstruction and trust-root authorization remain required. Direct Go L6.4a and L6.3d entrypoints retain their previously approved source/build prerequisites. Bridge header scripts/integratedartifactverify now enforces exact eight keys and rejects duplicate/case alias/null/empty/missing/unknown/trailing tokens; no alternate interpretation. New opt-in Verifier API requires independently authorized helper SHA-256 alongside absolute helper path (existing local fixture callers updated; no production callers or routes). Read bounded regular-file snapshot with no-follow/nonblocking and pre/post identity, compare pin; each execution uses Linux sealed memfd with WRITE/GROW/SHRINK/SEAL checks, descriptor execution through /proc/self/fd, empty inherited environment, close descriptor on success/failure. No fallback on unavailable seal/exec. Caller still authenticates the helper and host/kernel/runtime; fixture helper CGO_ENABLED=0 static Linux ARM64 only, not a portable launcher/sandbox or proof of external trust. Explicit no copy/deepcopy/pickle verifier state; single instance lock and external fresh challenge policy retained.

New scripts/negative_authority_fixture.py executes historical verifier snapshot against controlled, fully re-pinned and locally re-signed evidence, then same complete chain on hardened verifier. Original pass d50014f8-5f1e-4d87-80a7-18e61f3f05e9 exit 0, 6 semantic gaps demonstrated; final extension 0cbb5ff1-be65-4236-b189-d407aaab8667 exit 0, 64 PASS rows (including manifest/input snapshot checks). Nine fully re-pinned historical acceptances now explicitly rejected: duplicate source/build key, noncanonical build JSON, null effective field, unapproved env field, lock hash mismatch, missing source lock, dirty-state contradiction, contradictory exclusion. Real same runtime binary, existing archive/SBOM bytes, actual fixture collector signer and recomputed artifact/manifest/SBOM identities, not unrelated bad pin rejection. Duplicate controls last-key-wins equal. Prior path replacement accepted malformed signed binding only with controlled impostor executable, hardened path pre-snapshot wrong pin rejected and post-snapshot pathname/in-place mutation cannot alter verified helper bytes, valid exchange retry works. Symlink/FIFO/missing/wrong digest, sealed execution unavailable, copy/deepcopy/pickle and replay rejections passed. Header test 3 methods, 11 named subtests (4 frame, 7 header) PASS. Existing L6.4d real three-flavor integration rerun 126 PASS rows including new actual runtime build, fresh challenge and concurrency; actual archive-only rerun 85 PASS rows. Both use hardened helper contract. No original historical evidence overwritten.

Evidence initial /tmp/tunnel-l65.m6pv7p69 SHA256SUMS 70/70 (8908ba0871dd243a3733d75948e85c63b47654435243d4d4f7f0b1ab756bafc4); final /tmp/tunnel-l65-final.IJDFNNAg SHA256SUMS 129/129 (3f655566a7d4c4d88fedceed160d66305d401991b80245eca583c1d1908ccf56); REGRESSION-SHA256SUMS 11/11 (4281d6c8fd3243b9606f6ed723a7052651f15ad8f565dacdef969aed2c3cde2d); FINAL-SHA256SUMS 4/4 (7942abc0d0f72e1b82305277391fc20a3f8b8d96b732d7b565de18fece4957a4). Selected L6.1 final, L6.2a/b/c final, L6.2d final review, L6.3e and L6.4d 13 historical manifests 175/175 entries verified, including live unchanged L6.1/2 source references. Scoped untracked diff, gofmt and exact current source snapshots pass. Full regression 4d3559e5-7a9c-46dc-b18e-b5db88fc7032 confirmed getExecution completed exit 0, Go 64 tested packages PASS, 9 no tests, E2E 47.239s, Python 185/185 PASS 6.559s, license/archive shell exit 0, targeted Race x3 artifactprovenance/runtimeconfig/runtimecli/integratedartifactverify PASS. All recorded exits 0; no test timeout increase/new skip, no duplicate execution, no commit/push/restart/release. L6.5a scoped local verification PASS, L6.5 OPEN; remaining L6.5 broader cross-layer external pin/collector origin, persistent challenge freshness across lifetimes/restarts, host/path ABA and external source/build closure, helper portability/resource/deployment policy and production release gate not claimed. Authentic Cloudflared and full Syft/package/license semantics remain unverified. L6.2d.5d DEFERRED, L6.2d OPEN, L6.2e OPEN, L6.3 OPEN, L6.4 OPEN, Production NO-GO; FUSE54 unchanged, Serialized default/Experimental opt-in unchanged, L7 rollback not started.

### L6.5b — Replay and external authority boundary (2026-12-21, scoped final regression accepted; OPEN)

ROADMAP L6.5 and L6.3d/L6.4a/L6.4d/L6.5a review: previously single-instance successful acceptance and externally fresh challenge contract; no persistent replay ledger. New opt-in scripts/external_artifact_authority.py implements a private local SQLite registry with explicit trusted provisioning (exclusive create, mode 0600 in owner-only directory, directory fsync), independent registry ID, root public key digest and helper executable digest. Reopen existing mode=rw only, meta identity rechecked per connection, DELETE rollback journal and synchronous FULL, no automatic create/recovery/reset or overwrite. Signed canonical schema-1 grant contains registry ID, complete L6.4d expectation (all source/build/config/binary/archive/inventory/SBOM/license/companion pins, collector key and challenge), and pinned helper digest; exact fields, canonical reconstruction, independently pinned external root distinct from collector, separate Ed25519 domain tunnel-client/external-artifact-authority/v1. Grant signature via new strict framed --verify-grant mode of existing independently pinned sealed Go helper; no new crypto dependency, no production signing oracle. Root key provisioned out of band; signer fixture only. Registration requires actual signature, challenge unique within registry across flavor/build/key, never overwrites. Acceptance API takes only challenge selector and actual inputs, obtains all expectations and collector key from registered signed grant (not caller-offered evidence), rechecks root signature, reuses entire L6.5a integrated verifier, then atomically CAS on exact challenge/grant/signature and NULL accepted digest inside BEGIN IMMEDIATE. Commit before returning canonical result. Failed verification cannot consume; concurrent processes one successful commit; crash before COMMIT rolls back and permits retry, crash after COMMIT/before delivery consumes permanently (no redelivery, no exactly-once delivery claim). State stores digest of accepted record and grant, not secrets or raw artifact. No mutable evidence path from untrusted inputs, no changes to Runtime/Release production paths. Independent root/key authority is cryptographic and API separation; OS-private registry is local trust prerequisite, not privileged same-UID isolation.

Local actual fixture scripts/external_authority_fixture.py and scripts/external_authority_fault_fixture.py: primary 72 PASS rows including historical pins/snapshots, supplemental 62 PASS rows; real historical Linux ARM64 runtime binary/archives and collector signer, separate deterministic external test key, independently pinned static Go helper. Unknown grant/collector forged root grant, tampered/changed/noncanonical grant, wrong root/registry/helper, same root/collector, duplicate registration before and after consumption, cross-registry grant and evidence replacement, missing DB no recreation, symlink, all fail closed. Actual two independent Python worker processes reach deterministic post-verification/pre-CAS barrier, one commits, other rejected; new process replay rejected. Actual process os._exit 72 before executing COMMIT after UPDATE, next process accepts; os._exit 73 after COMMIT before return, next process rejects; persistent exact record digest, 4 consumed entries and SQLite integrity_check pass. Supplemental all three flavors accepted from externally signed grants, 6 directed cross-flavor evidence rejections and durable replay, real worker barrier with deliberately privileged fixture substitution of a differently signed grant during verification, exact CAS refuses stale verdict with no consumption, controlled restore permits valid retry, corrupt DB not recreated, hardlink and broad permissions rejected. Supplemental final 4 consumed entries. Go bridge tests cover independent root domain, wrong key, changed grant, wrong domain, trailing frame, truncated signature. Process restart actually exercised; host power-loss/reboot, distributed coordination, malicious host/same UID, filesystem snapshot/backup rollback or deliberate registry deletion/reprovision with reused ID are NOT protected/verified. Registry must remain durable and be treated as non-rollback state; key rotation/registry migration and external authenticated provisioning policy remain future work. This is not production authority or durable Byzantine storage; old single-instance verifier remains usable for scoped historical fixtures only and does not gain ledger guarantees unless wrapped.

Evidence /tmp/tunnel-l65b.KzAS2cLn: SHA256SUMS 55/55 (c08a9e8d7a8158762f127d7ef06b07d237ef9a3f07fdae23744f1e9a5b63b499), SUPPLEMENTAL-SHA256SUMS 24/24 (d92e77dd3c61efed85f349ea2be537c8aa149680952045aeb1050e1867fa9ae5), REVIEW-SHA256SUMS 4/4 (4de1bfbd7c4c9ceb6b20f063a1562c4febf2c0ea845822d87deaf4f1a619a4e7), L6.4d/L6.5a 9 historical manifests 293/293 verified; registry snapshots, grants/signatures, worker logs, source snapshots, exact scoped Git diff/gofmt/untracked whitespace review preserved. Actual L6.5a negative fixture rerun 64 PASS rows, L6.4d integration 126 PASS rows, historical archive-only 85 PASS rows using new helper, no regression of existing API by default. Python full 185/185 PASS 6.427s; license/archive shell PASS; race x3 artifactprovenance/runtimeconfig/runtimecli/integratedartifactverify PASS. Full Go regression e7d07919-ce62-4981-a545-907e54a395a0 nonblocking getExecution completed exit 0, no duplicate execution; 64 tested packages PASS, 10 packages without tests, E2E 48.572s, zero failures. REGRESSION-SHA256SUMS 134/134 (39b7a3fa579e42fd3d135c6e489af63bebff5fd27c1257f87d371aa57e989760); FINAL-SHA256SUMS 5/5 (2186983f206cf38c23624841e6562bd2107214d8b666ba2672e794ef685123ce). Current 222/222 manifest entries verified, all recorded exits zero except explicitly expected worker negative/crash exits. Local acceptance PASS, OPEN by design. Returned canonical record is the L6.4d record; durable acceptance proof depends on trusted registry plus signed grant, no separately signed external acceptance receipt. Registry grows with retained challenges (no expiry/pruning/production capacity policy); unique registry IDs and unpredictable challenges remain external issuer responsibility. No skip/timeout increase, commit/push/restart or production changes. L6.5b scoped local acceptance OPEN, L6.5 OPEN, L6.4 OPEN, L6.3 OPEN, L6.2d.5d DEFERRED, L6.2d OPEN, L6.2e OPEN, Production NO-GO; FUSE54 unchanged; Serialized default/Experimental opt-in unchanged; L7 not started.

### L6.5c — Durable Authority Lifecycle (2026-12-21, scoped local acceptance; OPEN)

Local reference implementation: bounded registry (4096 retained challenges, no pruning), canonical snapshot, independently supplied checkpoint digest, opt-in guarded acceptance, separate receipt domain and pinned receipt key, reference SQLite checkpoint store with CAS and retirement, durable key generation and dual Ed25519 rotation signatures. Keyed store checks current generation and transition signature inside its transaction. Actual local fixtures cover capacity, tampered consumed state, store lifecycle, real rotation and transition signatures, receipt domain separation, stale key rejection, retired rotation rejection, independent process rotation CAS (one accepts, one rejects), fresh process stale rotation rejection. Full regression execution 73aef6c4-12ee-40c4-8c6d-c3b2a84a6216 exit 0: Python 188/188 7.670s, Go full PASS E2E 44.351s, race x3 PASS, license/archive PASS. Evidence /tmp/tunnel-l65c-final.ZATCE60w; SHA256SUMS 7518342729ad47dc83283f995a4f0b38fa391be8c14ad794752aa15678b34f48; PROCESS-SHA256SUMS b0ce3b888ed6b5f4a2d70a3d3d1125aa8aa3fbd368518ff66b624c9132fc9180.

Scope limitations: reference store is not independent anti-rollback hardware or remote authority; simultaneous rollback not protected. Guarded acceptance and keyed store are not yet end-to-end integrated (transition signature/generation delivery mismatch); legacy API bypass, independently authenticated provisioning, root rotation of L6.5b grants, permanent old-key revocation, actual concurrent barrier at CAS, crash recovery across local/external commits and production deployment remain OPEN. Process fixture starts independent workers but does not prove simultaneous CAS arrival. No production claim. L6.2d.5d DEFERRED; L6.2d/L6.2e/L6.3/L6.4/L6.5 OPEN; Production NO-GO. No commit/push/restart or test timeout increase/new skip.

### L6.5c — Integration Hardening / dual COMMIT recovery (2026-12-21; OPEN)

Durable pending journal, keyed transition authorization, external receipt persistence, separate normal replay rejection and authenticated recovery, legacy consume guard, and retired key reuse rejection implemented locally. Regression 6ea2d4c4-d4dd-46d6-8bc4-5f7c9ab3d1d4 exit 0: Python 189/189 (10.143s), Go full/E2E 45.830s, race x3 and license/archive PASS. Supplemental actual fork/os._exit(73) faults before and after external COMMIT, plus exception faults, wrong signature rejection and parent recovery PASS (5.373s). Evidence /tmp/tunnel-l65c-dual.yjVBpvKd; SHA256SUMS efdb503fd5b09d4498e436d91f5ef6004ba0409ff04d590d15bdbbc3d4f0d6aa; CRASH-SHA256SUMS 1084d92e857fbb3e5a53836bb185de13129fec9ba2b5cb299a8d64a32d13af35.
Limitations: parent recovery reopens database but is not a fresh exec; receipt delivery after final local COMMIT is not guaranteed; authorization callback and receipt key provisioning remain trusted; legacy registration can change snapshot while pending; cross-generation pending recovery, Grant Root Rotation, migration and true CAS barrier remain OPEN. No independent anti-rollback root. L6.2d.5d DEFERRED; all prior OPEN unchanged; Production NO-GO.

### L6.5c — Guarded root rotation and checkpoint migration (2026-12-21, OPEN)

Guarded rotation validates signatures from both roots over an operation-specific canonical payload. One local SQLite transaction updates the root and generation, retains revoked grant tombstones and root history, and persists the exact migration transition. The checkpoint snapshot commits to the root generation and history once present. Recovery opens the registry with the independently authorized new root and uses the existing authenticated checkpoint recovery path. The checkpoint store requires a valid signature from its current transition authority. The local journal clears after verification of the pinned receipt signature.

The Linux fixture covers the successful path, forced process exit after local commit, forced process exit after external commit, and recovery via fresh subprocess execution. The externally committed case also rotates the checkpoint transition key, rejects the stale signature, and retrieves the one persisted receipt under the new generation. Two workers reach a pipe barrier after signature verification and immediately before BEGIN IMMEDIATE. One commits and the other hits the pending journal guard after acquiring the writer lock. This exercises the writer race and pending fence, with the losing request stopping before the SQL CAS. The provisioned checkpoint store is a local reference requiring independently managed storage, signing and authorization. Simultaneous rollback of both stores and guaranteed delivery after the final local commit remain outside this acceptance. L6.2d.5d DEFERRED. L6.5c and prior OPEN stages remain OPEN. Production NO-GO.

Regression dfbfc6ba-d794-41d1-af50-87c3db38e7b6 completed with exit 0. Python 191 tests passed. Go full regression passed with E2E 47.428s. Targeted race x3 and license/archive tests passed. Evidence /tmp/tunnel-l65c-migration.Sr4EXpsc. SHA256SUMS 19 entries verified, digest ed592143f069f402d6404b98c4ebeac962526d72b7e8dc9c8e66b29cfc9e1b97.

### L6.5c — Final local acceptance (2026-12-21, OPEN)

The checkpoint writer race starts two independently signed transitions at the same checkpoint. Both reach BEGIN IMMEDIATE via a deterministic barrier. The actual SQL UPDATE reports one row for the winner and zero for the loser. Receipt delivery stores the exact record and pinned-key signature in the same local transaction that clears the pending journal. A fresh process exits after that transaction and before returning a reply. The caller subsequently retrieves the same committed receipt without another external transition. The root is rechecked inside the delivery transaction, so a pre-opened connection cannot authorize delivery under a retired root. The fixture also checks wrong record identity and retirement rejection.

Authority review. Delivery requires a trusted caller, an independently known record digest, the pinned receipt key, and a current checkpoint from the configured authority. The recovery API assumes caller authentication at the transport boundary. Both the original response and retries carry the same receipt. Applications must deduplicate delivery. The implementation caps retained delivery rows at 8192, preserves old receipts, and rejects new staging at the cap. The local reference store still requires independently controlled storage and authorization for an anti-rollback deployment. Simultaneous rollback of both stores remains outside scope. L6.2d.5d DEFERRED. L6.5c and existing OPEN stages remain OPEN. Production NO-GO.

Regression af9f757f-6602-4d56-b14c-74df84ea927b completed with exit 0. Full Go E2E 48.904s, targeted race x3, and license/archive passed. After the Python root-fence change, full Python 193 tests passed under 114c9f48-081e-4c91-8b0d-639262ec9f60. Final specialized suite of three tests passed, including the additional pre-opened-connection fixture. Go sources were unchanged by that review. Evidence /tmp/tunnel-l65c-acceptance.iYHqAEZW.

### L6.5c — Final review and local closure

The scoped Linux ARM64 reference lifecycle is CLOSED locally. Older entries record the status of their respective runs. Guarded acceptance, rotation, pending recovery and receipt redelivery now recheck the root under the SQLite writer lock. A connection opened before rotation cannot authorize pending recovery or receipt redelivery after rotation. The writer race rejects stale authority before mutation. The separate SQL writer fixture still proves one successful update and a zero-row CAS loser. Committed receipt recovery remains at-most-once acceptance with repeatable retrieval by an authenticated caller.

Production remains NO-GO. Release admission still requires verified sealed offline build and output provenance (L6.2d.5d DEFERRED), external trust-root and signing operations, independently maintained anti-rollback checkpoint state, authenticated receipt delivery with deduplication, and retention/capacity policy. Production platform, hosted runtime and upstream cancellation/ACK acceptance remain subject to M5.8. Serialized default, Experimental opt-in and FUSE54 disposition are unchanged. Other OPEN and DEFERRED milestones retain their existing status.

L7 isolated rollback rehearsal preflight started. The checked L6.4b and L6.4c archives have distinct package hashes but their embedded runtime SHA-256 is identical. The L6.4a rebuild and L6.4d alternate runtime also match those executable bytes. The rehearsal needs separately admitted current and previous executables, independently pinned provenance and an isolated recovery target. No restore or deployment was performed.

Evidence /tmp/tunnel-l65c-close.bhuQTNlK. Historical verification covered 33 manifests and 623 matching entries. Python full rerun passed 194 tests after updating the race fixture to assert the new stale-root rejection. Initial full Go failed TestBridgeUnexpectedExitSetsRetryDelay on an error-text mismatch. Its isolated test and full uncached rerun passed without Go source changes. E2E 44.424s, targeted race x3, license report and archive checks passed. Original failed runs and manifest are retained. VERIFIED-RUN-SHA256SUMS verifies the original preflight prefix under its own filename and FINAL-SHA256SUMS pins the expanded preflight log separately.

### L7 — Isolated activation rehearsal (OPEN)
Local fixture verifies distinct binary pins, version smoke, atomic symlink replacement and directory fsync, process exit before/after replacement, retry and wrong-pin rejection. Evidence /tmp/tunnel-l7-activation.lGaacsN2. Previous binary is a local committed-source build, not independently signed release admission. No durable transaction journal, service health validation, concurrent activation or power-loss acceptance yet. Production NO-GO; no production changes.

### L7 — Durable rollback journal (scoped local fixture; OPEN)
Implemented rollback_transaction.py with fsynced journal replacement, flock serialization, generation check, Ed25519 fixture admission, precommit restoration and postcommit recovery. Actual process exits at journal, switch and commit boundaries passed; stale generation, injected health failure and invalid signature rejected. Evidence /tmp/tunnel-l7-journal.mnW9h8DN. Health probe is executable --version, not service readiness. Fixture signing key is locally generated; independent production provenance admission, concurrent writer fixture, immutable input handling and full regression remain pending. Production NO-GO.

### L7 — Writer and artifact admission acceptance (OPEN)

Linux local fixture uses two forked writers released from a held flock with the same expected generation. One commits and the other rejects a stale generation. The verifier captures the configured public key, verifies the exact manifest snapshot, checks a regular-file binary snapshot against the signed digest and runs the probe from a sealed memfd. Fixture checks pathname replacement and sealed write rejection. The active symlink still refers to a private filesystem slot whose integrity depends on operator control. Test keys are local and no external signer is established.

Separate Fx E2E launched both existing pinned Runtime binaries against the existing loopback Mock Tunnel Service and MCP server. Health surface, successful poll and MCP tool delivery passed for both. This service test is separate from the transactional smoke probe. Evidence /tmp/tunnel-l7-boundary.JIfPty4T. Production NO-GO. L7 OPEN.

### L7 — Transactional Fx probe (OPEN)
Actual loopback Fx health, polling and MCP delivery now gate transaction commit through a sealed executable snapshot. Optional independent public-key digest pin, same admitted bytes for probe, post-probe admission comparison and exception recovery added. Two local integration tests passed, including injected double health failure preserving pending journal and successful subsequent real Fx recovery. Evidence /tmp/tunnel-l7-integrated.GGVOuMxs. Active symlink remains mutable after commit; post-probe check is not a complete TOCTOU solution. Key pin is optional for legacy fixture and signer is local; external provenance authority remains pending. Production NO-GO.

### L7 — Isolated rollback rehearsal (OPEN)

Scoped verified-object storage, mandatory key pinning and real Fx failure/recovery fixtures implemented. Complete regression evidence: /tmp/tunnel-l7-storage.7VsoJ2DY. Remaining production gates include independently provisioned signer trust and protected journal/storage deployment. Production NO-GO.

L7 verification: 2 specialist tests, full Python regression (project Python 3.11 venv) and go test ./... passed. Evidence /tmp/tunnel-l7-storage.7VsoJ2DY/FINAL-SHA256SUMS. Earlier environment and fixture failures are retained. L7 OPEN; Production NO-GO.

### L7 — External Authority & Protected Storage (OPEN)

Scoped local implementation and deterministic fault fixtures added. Full regression and SHA-256 evidence: /tmp/tunnel-l7-authority.wnkgnvpw. Production requires independently hosted checkpoint authority, protected keys and storage, and operational recovery validation. Production NO-GO.

L7 scoped verification passed: 6 specialist fixtures, 202 Python tests and go test ./.... Evidence /tmp/tunnel-l7-authority.wnkgnvpw/FINAL-SHA256SUMS. L7 OPEN; Production NO-GO. Independent host deployment remains unverified.

### L7 — Independent Trust Boundary (OPEN)

Isolated cross-UID acceptance implemented. Full non-cached regression evidence: /tmp/tunnel-l7-uid-acceptance.17HSvmz0. Independently operated authority and production storage provisioning remain outstanding. Production NO-GO.

L7 scoped acceptance passed. Non-cached Go regression exposed a Codex bridge exit-status race; normalized the terminal exit status and passed 20 focused repetitions and the full go test -count=1 ./... run. Python 202 tests and cross-UID fixture passed. Evidence /tmp/tunnel-l7-uid-acceptance.17HSvmz0/FINAL-SHA256SUMS. L7 OPEN; Production NO-GO.

### L7 — Production Gate Review (OPEN)

Scoped resource isolation and protected deployment verification implemented. Remaining gates include independently operated authority, protected anchor custody, host-level resource controls and operational recovery drills. Evidence: /tmp/tunnel-l7-resource.A5Dksacv. Production NO-GO.

L7 scoped acceptance passed: isolated UID deployment, 208 Python tests, Go race and full non-cached regression. Prior race failures and focused retests are retained. Evidence /tmp/tunnel-l7-resource.A5Dksacv/FINAL-SHA256SUMS. L7 OPEN; Production NO-GO.

### L7 — Operational Recovery and Production Gates (OPEN)

Scoped readiness implementation and isolated tests are available. Production still requires independently provisioned keys and checkpoint anchors, a protected system service deployment, effective host CPU and storage quotas, and an off-host recovery drill. No production deployment was performed. Evidence: /tmp/tunnel-l7-readiness.oE4jijl6. Production NO-GO.

L7 scoped readiness verification passed: host fixture, unit syntax, cross-UID isolation, Python regression, Go race and non-cached regression. The host fixture explicitly blocked the CPU production gate. Evidence /tmp/tunnel-l7-readiness.oE4jijl6/FINAL-SHA256SUMS. L7 OPEN; Production NO-GO.

### L7 Production Gate Closure & Disaster Recovery Drill — OPEN

Scoped implementation and local fault drills are available. Remaining gates require an independently administered witness and recovery host, protected root and key provisioning, system-manager CPU enforcement, a dedicated bounded state filesystem, independent backup retention and a real off-host restore. Witness storage rollback beyond the independently pinned floor and witness-key rollover require a separate operational ceremony. Production NO-GO. Evidence /tmp/tunnel-l7-closure.vOuamDU5.

L7 verification: 10 focused disaster-recovery tests and 220 Python tests passed. Go race and full non-cached regression passed. Local tmpfs ENOSPC and memory/PID enforcement passed. System CPU, production filesystem quota and actual off-host recovery remain unverified. Evidence /tmp/tunnel-l7-closure.vOuamDU5/FINAL-SHA256SUMS. Production NO-GO.

### L7 System-Level Acceptance & Off-Host Disaster Recovery — OPEN

System CPU quota, bounded persistent ext4 capacity and local witness rotation are verified. Remaining gates are kernel user-quota enforcement on a supporting host, independent witness and anchor custody, and an actual off-host restore and key-rotation drill. The scoped SSH drill uses compactvision; independent service custody still needs separate provisioning. No production deployment or restart. Evidence /tmp/tunnel-l7-system-acceptance.xDV3NpYs/FINAL-SHA256SUMS. Production NO-GO.

L7 verification: 12 focused tests, 222 Python tests, Go race and full non-cached regression passed. System CPU quota and bounded ext4 remount passed. Kernel user quota and off-host recovery remain blocked. Evidence /tmp/tunnel-l7-system-acceptance.xDV3NpYs/FINAL-SHA256SUMS. Production NO-GO.

### L7 off-host acceptance — scoped PASS, L7 OPEN

The compactvision SSH restore and witness rotation drill passed. Remaining production gates include independent witness and anchor custody under a separately administered restricted identity, and kernel user quota on a supporting host. No production deployment or restart. Evidence /tmp/tunnel-l7-offhost-acceptance.W9WkxDzK/FINAL-SHA256SUMS. Production NO-GO.

### L7 Independent Witness Custody — scoped acceptance

On compactvision a transient systemd DynamicUser witness denied client UID access to its private Ed25519 key and anchor. A separate loopback sshd enforced a forced command and returned a verified signature. Temporary units, keys and SSH daemon were removed. Prior off-host rotation and restore evidence remains valid for its scoped test. The remote ext4 quota mount failed with ESRCH and quota_v2 is unavailable. The UID drill does not establish full production custody or rotation under that UID. L7 OPEN; Production NO-GO. Evidence /tmp/tunnel-l7-custody.ll6hIABz/FINAL-SHA256SUMS.

### L7 Integrated Witness Acceptance — OPEN

Existing isolated UID and off-host rotation evidence is retained. The combined restricted-UID rotation and restore transaction remains unverified. compactvision reports quota_v2 missing; the matching linux-modules-extra-5.15.0-1083-gcp package is available in the configured package index. No package or kernel change was made. Python 3.8/OpenSSL 1.1.1 require a test adapter; production service compatibility remains open.

The overflow stress fixture now allocates its large input before starting the existing five-second deadline. This removes allocation from the timed section. See the recorded failed experiment and subsequent Race ×3 and full regression results. Evidence /tmp/tunnel-l7-integrated.w25iJJUt/FINAL-SHA256SUMS. Production NO-GO.

### L7 Integrated Witness Acceptance — scoped results

The compactvision drill passed rotation, historical anchor verification and off-host restore under the separate nobody UID. Client key read and trust-file write attempts were denied. The transport used SSH plus sudo; forced-command SSH was verified separately in the earlier transient drill. Production restricted-SSH integration remains open.

The production signer now uses OpenSSL EVP Ed25519 via libcrypto, tested on Python 3.8/OpenSSL 1.1.1 and the local runtime. The matching linux-modules-extra-5.15.0-1083-gcp package contains quota_v2.ko and quota_tree.ko. Archive size 61,332,188 bytes, installed size 411,407 KiB. APT simulation proposes one new package and no removals. No module was installed or loaded. EDQUOT remains unverified pending authorization.

Evidence /tmp/tunnel-l7-integrated.w25iJJUt/FINAL-SHA256SUMS. L7 OPEN; Production NO-GO.

### L7 Isolated Persistent Quota — scoped acceptance

On compactvision, the authorized linux-modules-extra-5.15.0-1083-gcp installation completed. Kernel 5.15.0-1083-gcp remained unchanged; quota_v2 and quota_tree were loaded. A private mount namespace and disposable ext4 loop image produced kernel EDQUOT for a non-root UID. The quota limit and usage survived unmount/remount. Unlink released the usage and a subsequent fsync write succeeded. The fixture unmounted and removed its temporary image. Earlier failed attempts are retained in the evidence directory.

Evidence /tmp/tunnel-l7-edquot.cJLANTlH/FINAL-SHA256SUMS. This scoped result does not close the remaining independent witness custody, restricted SSH, or disaster recovery Production Gates. L7 OPEN; Production NO-GO.

### L7 Production Gates — remaining

The isolated compactvision UID, forced-command SSH, protected checkpoint, rotation and crash-recovery drill passed. Keep the Production gate open until independent administrators provision and verify the production trust roots, protected deployment, restricted SSH policy and off-host anchor/backup custody. Exercise the final operational recovery procedure with the production-equivalent transport and independently retained latest anchor. Existing EDQUOT, ENOSPC, CPU, OOM and off-host evidence remains scoped to its original drills. L7 OPEN; Production NO-GO.

Evidence location is recorded in NOTE.md.

### L7 Operational Recovery — remaining production gates

The isolated two-host recovery drill passed. Before production approval, independently provision and administer recovery roots, SSH credentials, latest-anchor custody and backup retention. Exercise actual host replacement and operational recovery using the production custody and access policy. The drill used a privileged test custodian and simulated primary loss by deleting its isolated data tree. L7 OPEN; Production NO-GO.

Evidence location is recorded in NOTE.md.

### L7 Final Production Gates — remaining

Isolated root custody, durable Anchor CAS, SSH key retirement and fresh-process recovery passed. Independently provision production administrators, protected deployment, trust roots, resource policy and retained backups. Verify session draining on revocation and perform a physical host replacement drill under the production access policy. L7 OPEN; Production NO-GO. The current gate matrix is referenced in NOTE.md.


### L6–L7 Final Consolidation — historical OPEN snapshot

- L6.2d.5d remains DEFERRED. Real offline builds exceeded the 256 MiB hard workspace even with serial compilation, miss-only cache, disabled DWARF and disabled inlining. No boundary relaxation is accepted.
- L6.2d and L6.2e remain OPEN until the build and final provenance gate pass. Reuse scoped L6.3–L6.5 evidence; L6.5c is locally closed and parent gates remain OPEN.
- L7 scoped isolation, quota, witness and recovery drills are retained. Independent production custody, actual host policy and operational disaster recovery require production administrators.
- Production NO-GO. No new L7 expansion or deployment is authorized. Consolidation matrix and integrity findings: /tmp/tunnel-l6-l7-consolidation.latest.

### L6.2d.5d Bounded Build Scratch Storage — feasibility only

An isolated offline Linux ARM64 Go build passed with separate 768 MiB scratch and 256 MiB work tmpfs mounts. Sampled peak usage was 680184 KiB scratch and 31272 KiB work. This measures cache and temporary files together. It does not establish a disk quota or production mount contract.

The host has mkfs.ext4 and fusermount3 but no fuse2fs executable. A loop-backed filesystem requires privileges unavailable to the current unprivileged workflow. A disk-backed implementation needs an independently enforced capacity, mount audit and lifecycle integration before admission. Do not substitute an unbounded directory or silently enlarge HardWorkspace.

L6.2d.5d remains DEFERRED. L6.2d remains OPEN. Production NO-GO. No L7 expansion. Evidence: /tmp/tunnel-l625d-measure.latest.

### L6.2d.5d Disk-backed Scratch — integration candidate

The ext4 loopback mount probe passed. Added a candidate global scratch reservation and generation/quarantine unit fixtures. Python regression passed. The candidate is not yet connected to BuildExecutor or the mount auditor. Real disk-backed ENOSPC, cancellation, crash, unmount failure and full offline build acceptance remain outstanding.

Retain 768 MiB scratch, 256 MiB HardWorkspace and 480 MiB sealed input budget. L6.2d.5d DEFERRED, L6.2d OPEN, Production NO-GO.

### L6.2d.5d disk scratch integration candidate

BuildExecutor accepts an opt-in trusted scratch provider and reserves scratch capacity through cleanup. The candidate mount auditor recognizes a separate bounded ext4 mount. The default build contract remains unchanged.

Python and Go regressions passed. The privileged provider, actual disk-backed full offline build, and ENOSPC, cancellation, crash and unmount-failure integration fixtures remain unverified. The mount probe alone does not establish these contracts. L6.2d.5d DEFERRED, Production NO-GO.

### L6.2d.5d Final Integration — partial

BuildExecutor retains the scratch handle before provisioning, quarantines capacity while process cleanup is pending, and retries cleanup through the pending list. Python regression passed. Full Go race failed in TestMultiplexedReadCloseAndResponseLimit with context deadline exceeded. Focused race x3 passed. A trusted privileged disk provider and real disk-backed fault/build acceptance remain outstanding. Noninteractive sudo requires a password in this environment.

L6.2d.5d remains DEFERRED. Production NO-GO.

### L6.2d.5d provider lifecycle candidate

Added the owned scratch handle lifecycle and mount identity verification hook. The privileged backend and real disk-backed build/fault acceptance remain outstanding. Sequential Python, Go and Go race regressions passed. Evidence: /tmp/tunnel-l625d-provider.latest. L6.2d.5d DEFERRED, Production NO-GO.

### L6.2d.5d privileged backend candidate

Private-namespace ext4 loop allocation, identity verification, ENOSPC and write recovery, unmount and disposal passed in the root-only live fixture. Full disk-backed BuildExecutor execution and crash, cancellation, unmount-failure and generation integration remain unverified. L6.2d.5d DEFERRED, Production NO-GO.

### L6.2d.5d physical allocation candidate

The privileged backend now preallocates the image and detaches through the verified loop descriptor. The isolated live ENOSPC and cleanup fixture passed. Full nonprivileged disk-backed BuildExecutor integration and crash/cancellation/unmount failure fixtures remain open. L6.2d.5d DEFERRED, Production NO-GO.

### L6.2d.5d descriptor transport candidate

A bounded Unix sequenced-packet descriptor transfer verifies peer UID and generation and rejects truncated or invalid responses. Unit test passed. It is not integrated with the privileged supervisor or BuildExecutor. Cleanup confirmation, mount namespace handoff, disk-backed offline build and fault acceptance remain open. L6.2d.5d DEFERRED, Production NO-GO.

### L6.2d.5d Final Integration — local acceptance

The privileged scratch supervisor owns the 768 MiB ext4 image and loop device.
A permanently unprivileged worker receives only a directory descriptor over
SCM_RIGHTS. The supervisor and worker share the mount before the worker enters
its private user/mount namespace. The worker transfers cleanup ownership before
exiting. The supervisor confirms unmount and loop detachment before clearing
the global generation lock. A nonempty lock marker blocks new admissions after
an unexpected supervisor exit and requires verified recovery.

The actual offline Linux ARM64 runtime build passed with Go -p=1, a 256 MiB
workspace and 480 MiB sealed-input budget. Runtime SHA-256
d1b17e789219d041aafa8236a42fe0b3183b83f10f787717c2e98ef8e8e0d5d0.
SIGTERM and SIGKILL worker drills passed busy-unmount quarantine, generation
fencing and verified cleanup. Python 236/236, Go 64 packages and Go Race
64 packages passed sequentially. The first Python run lacked L7 fixture
environment variables and is retained alongside the successful run.

Evidence: /tmp/tunnel-l625d-final.DEL1l5zz. The build supervisor snapshot and fault snapshot are
archived separately. The local fixture transfers cleanup ownership to the
supervisor; automatic recovery of a killed privileged supervisor remains
unverified. Production remains NO-GO. No commit, push or service restart.

Final source-matched disk build rerun passed with the archived supervisor snapshot and the same runtime SHA-256.

### L6.2d.5d Supervisor Crash Recovery — local acceptance

The root-owned generation journal is held under an exclusive flock. Privileged
mount subprocesses inherit the lock, preventing recovery from racing provisioning.
A fresh privileged recovery process verifies the protected generation directory
and loop backing device/inode. A pinned loop remains quarantined. Cleanup clears
the journal only after the backing association and image are gone.

Actual supervisor SIGKILL and fresh-process recovery passed. A surviving worker
blocked recovery until its termination; verified detach then permitted the next
generation. The journal lives under /run and covers process restart. Malformed
or legacy journals fail closed and require operator review. Recovery must run
as root from a reviewed, root-owned snapshot in a private mount namespace.

Python 236/236 and full Go passed. The standard full Race run intermittently
hit existing five-second deadlines in two 16 MiB MCP tests. Full Race passed
with package parallelism -p=1, 64 packages, without timeout changes or skips.
Failure logs are retained. Evidence: /tmp/tunnel-l625d-crash-final.m9ruXHc1.
Production remains NO-GO. No commit, push or service restart.

Final acceptance also exercised automatic supervisor startup reconciliation.
A Race run exposed a child-wait notification timing window. The stdio transport
now closes a broadcast completion channel after process wait, so every waiter
observes completion. The targeted Fx lifecycle Race test passed three runs.
Final sequential Python, Go and serial-package Go Race passed. Prior failed
Race attempts remain in the evidence directory. Production remains NO-GO.


### L6.2d.5d Final Acceptance — local closure

Local acceptance passed. Python 236 tests, full Go, and full Go Race
(`-p=1`) ran sequentially with existing deadlines and no added skips.
The real disk-backed offline Go build passed. Runtime SHA-256
`7ff79144d6ec2726293bbc1c930b7cdcfc41542a71c60ddade2395d3ebbdc643`.

Security review covered supervisor SIGKILL recovery, generation journal and
exclusive lock ownership, SCM_RIGHTS transport, pinned-resource quarantine,
verified loop backing identity and capacity reservations. The journal is under
/run and covers process crashes within the host boot. Malformed or ambiguous
ownership fails closed. The 768 MiB scratch charge covers the 480 MiB sealed
input and 256 MiB workspace budgets with remaining filesystem overhead.
The supervisor snapshot is verified before root execution. Cleanup left no
generation directory and the retained budget lock is empty.

Evidence: /tmp/tunnel-l625d-releasecheck.7kIjINcS (SHA256SUMS).
Successful and failed attempts are retained, including prior crash fixtures
and regression environment failures. Production remains NO-GO. No commit,
push or production service restart was performed.


### L6.2 Integrated Final Review — 2026-12-22

L6.2d.5d disk-backed build and supervisor crash recovery are locally
accepted. Existing sequential Python 236, Go 64 and Go Race 64 results and
SHA-256 evidence were verified. No tests or builds were repeated for this review.

L6.2e remains OPEN. The accepted disk fixture calls BuildExecutor without
a provenance record or HEAD. The next integration must bind the admitted
source, selected dependency closure, toolchain and effective build settings
to the actual build, and verify linked version, binary metadata and digest.
A dirty local inventory cannot serve as release-approved source.

L6.3 effective-config and L6.4 artifact/archive/SBOM scoped fixtures passed.
Their existing evidence uses separately pinned artifacts. Bind the newly
built binary and approved records through the config and artifact verifiers
before closing the parent gates. L6.5c reference lifecycle is locally closed.
Parent authority acceptance still requires independently trusted keys,
fresh checkpoints and anti-rollback custody. L7 isolated drills remain
scoped; production provisioning and host replacement remain external gates.

Review evidence: /tmp/tunnel-l62-review.PbpaT0yU (SHA256SUMS).
Production NO-GO. No commit, push or production restart.


### L6.2e Final Build Provenance Acceptance — in progress

Implemented local sealed-view, source/HEAD, selected dependency, toolchain
and effective-environment binding. Disk builds now require a pinned final
authorization and verify the linked version, binary metadata and output
digest before returning evidence. Added negative pin, source, generation
and output boundary fixtures.

Six focused tests passed. Offline preflight resolved 521 packages and
66 modules. The local chain and output verifier passed against historical
artifacts. The initial module preflight required ZIPs absent from the
sealed cache; extracted module and go.mod hashes are verified against
go.sum without adding duplicate ZIPs to the capacity budget.

Actual privileged disk acceptance remains pending Primary Session sudo
authentication. Python, Go and Go Race full regressions have not started.
Evidence: /tmp/tunnel-l62e-evidence.qfFYs5xj. Production NO-GO. No commit, push or service restart.


### L6.2e Final Build Provenance Acceptance — local closure

Linux ARM64 runtime disk-backed offline build passed with mandatory sealed
source/HEAD, selected dependency closure, toolchain view, effective Go
environment and pinned provenance receipt. The output transaction verified
linked version, binary metadata and SHA-256 before returning evidence.
The local source inventory is dirty and is not release-approved.

Runtime SHA-256:
`0b163d7f6c13ade7170603cd31a9a4a14ddddbc0cc432b49f54a36f8afe0708b`

The same runtime passed the L6.3 signed effective-config binding, L6.4
archive/SBOM identity and L6.5 guarded local authority and replay rejection
fixtures. The fixture keys and minimal SPDX seed are local test material.
Production signing, exhaustive release SBOM and independently operated
authority remain separate gates.

Six new negative tests passed. Python 242 passed, followed by Go and Go Race
(`-p=1`); the uncached Go runs each passed 64 packages. No test deadlines or
skips were added. Earlier preflight failure and cached results are retained.
The generation directory was removed and the retained budget lock is empty.

Evidence: /tmp/tunnel-l62e-final.N01ImLAR (SHA256SUMS).
Production NO-GO. No commit, push or production service restart.


### L6 Integrated Final Review — local review complete

L6.1–L6.5 scoped local contracts are verified. The Linux ARM64 runtime
sealed build and local signed artifact/authority chain passed. Production
approval remains open. See the stage matrix and ordered follow-up work in
docs/message-driven-stdio-design.md and /tmp/tunnel-l6-final-review.kFACUjwe/review.md.

Next, approve the clean release source and flavor/platform matrix, extend
sealed build and actual executable config/SBOM evidence, then validate
independent signing and authority custody. Coordinate L7 operational recovery
and M5.8 hosted/platform gates with authorized administrators before a
Production Readiness Review. Production NO-GO. No tests repeated, commit,
push or service restart.


### Release Build Matrix & Source Admission

- Local contracts cover Linux, macOS and Windows on amd64/arm64 and the
  full, runtime and runtime-cloudflared flavors (18 combinations).
- Clean Git source and HEAD, workflow, Go view, build and dependency closure
  are bound to an independently supplied policy digest. Full requires a
  pinned Admin UI asset record. Companion flavors require separately pinned
  cloudflared bytes, manifest and provenance.
- The disk backend is currently native Linux ARM64 only. Native platform
  acceptance, independently approved policies and full release workflow
  execution remain open. Native Linux ARM64 runtime disk acceptance passed
  against clean HEAD 3768a3d. Production NO-GO.


### Release Offline Input Provisioning

Local Linux ARM64 provisioning and sealed runtime-cloudflared and full
builds passed against clean HEAD 3768a3d. The full build required a
cache/output placement adjustment within unchanged resource limits.
Cross-platform native acceptance and independently approved production
policies remain open. Production NO-GO.

### Release Artifact Integration

- Linux ARM64 archive, SBOM and local authority exchanges were assembled for
  all three flavors. Independent-pin and cross-flavor fixtures pass.
- Final acceptance is blocked. Clean HEAD 3768a3d lacks the
  --effective-config diagnostic implemented in the working tree. All three
  admitted binaries fail the required effective-config gate.
- Next, align the clean release source with the L6.3 implementation under an
  authorized source-baseline update, then rebuild only affected artifacts
  and verify the signed release chain. Production NO-GO.

### Release Source Baseline Alignment — local acceptance

Atomic commit e84eeb7168753eba9822fb1a8b1103f73107da38 contains
the 232 approved files. Committed blob hashes match the approved manifest.
A separate clean checkout produced all three Linux ARM64 disk builds.
Actual effective-config diagnostics, archive and SPDX verification, release
policy and sealed-view binding, local L6.3–L6.5 signed chains and targeted
substitution rejection passed. Local fixture keys grant no production trust.

runtime SHA-256: 8a6b8879427ea2edda12b75ed0479337b57b60a84ba068202e2d2856a2fe14d3
runtime-cloudflared SHA-256: 12095581c131273fd675eeb9e0ea0c21bd26521b57d51054fdb7105c23e9f3c1
full SHA-256: cb8e40ec300bb8f30beb21df296db484d6f210c03c5f511e23688462a8a327f4

Evidence: /tmp/tunnel-release-aligned.latest (path pointer).
Initial checkout bytecode rejection and provisioning failures are retained.
The runner was separated from the clean checkout. Capacity limits remain
480 MiB sealed, 256 MiB workspace and 768 MiB scratch.
Cross-platform native acceptance and independent production authority remain
open. Documentation updates after acceptance are uncommitted.
No push or production service restart. Production NO-GO.

### Release Matrix — remaining acceptance

Linux AMD64 native version and effective-config passed on compactvision
for all three flavors. Local release-chain acceptance passed on ARM64. Cross-build and
native evidence are recorded separately at /tmp/tunnel-native-transfer.CTwyzT6q.
macOS and Windows builds and native acceptance are DEFERRED until suitable
runners and platform-specific execution contracts are available. Both
architectures and all three flavors remain open on each OS. Independent
production authority remains required. Production NO-GO.

### Native Acceptance Integration

Shared build-host validation, native collection and Release Chain v4
verification are integrated locally. Existing Linux artifacts were checked
from their saved evidence. Local fixture authority does not establish
production trust. Continue macOS and Windows build and native acceptance on
matching runners, followed by release workflow integration. Production NO-GO.
Evidence: /tmp/tunnel-native-integration.SGQxuWFW

### Deferred platform acceptance

- DEFERRED: macOS ARM64/AMD64, all three flavors, build and native acceptance.
- DEFERRED: Windows ARM64/AMD64, all three flavors, build and native acceptance.
- Establish platform-specific safe native execution and evidence collection
  before marking any of these combinations passed.
- Production authority and release workflow gates remain open.

These items do not block L6 conditional local development closure.
Evidence: /tmp/tunnel-l6-closure.qNgkbZKS

### L7 Conditional Final Closure

Local development acceptance is complete. Independent production custody,
host replacement, credential revocation and session draining, retained
off-host backups and production resource policy remain DEFERRED. Production
NO-GO. Evidence: /tmp/tunnel-l7-closure.cyCU2GMt

Development order
1. L7 conditional local closure.
2. M5 local final review and closure, preserving hosted and platform gates.
3. M6 Terminal Toolkit unsolicited execution notification integration.

External acceptance remains separately authorized and does not block the
next local development stage.

### M5 Local Final Closure

Local implementation review is complete. Hosted Control Plane, upstream
compatibility, macOS/Windows native acceptance, production resource policy
and trust/deployment gates remain DEFERRED. Serialized remains the default.
M6 local Terminal Toolkit receiver coordination follows this closure;
hosted dispatch remains prohibited. Evidence: /tmp/tunnel-m5-local-final.YbiAcP21. Production NO-GO.

### M6 — Local unsolicited notification integration

- M6.a Local Receiver Acceptance: experimental router opt-in, trusted local
  execution binding, conversation and physical-generation checks, bounded
  queue, terminal-event deduplication, disconnect fencing. Local tests pass.
- M6.b Terminal Toolkit publisher: local opt-in binding and terminal notices
  implemented; child-process exchange with the Go receiver passed.
- M6.c Local end-to-end acceptance: Go SDK MCP sessions with the Node
  wire fixture, bounded receiver and scoped polling recovery passed.
  Live TypeScript SDK build/session remain pending dependency availability.
- M6.d Hosted dispatch and conversation wake-up: DEFERRED pending independent
  Hosted Control Plane support and acceptance. Production NO-GO.

Serialized remains the default. Multiplexed remains experimental opt-in.

M6 local review is conditionally closed. Remaining gates are TypeScript Build,
live TypeScript SDK acceptance and separately authorized hosted dispatch.
Production remains NO-GO.
