# P13.0 Productization Gap Analysis

## 範圍與判定

本次為兩專案的本機原始碼與文件審查。P13.1–P13.7 為後續開發順序，僅納入現有能力尚未涵蓋的產品操作需求。Production 維持 NO-GO。既有測試與隔離驗收結果沿用，未執行新的正式環境操作。跨平台與遠端 CI 仍依 P12 記錄為待驗收。

## 現況與缺口

| 階段 | Terminal Toolkit 已有 | Tunnel Client 已有 | 剩餘工作 |
| --- | --- | --- | --- |
| P13.1 安裝 | docs/installation.md、package.json、scripts/stage-preview.sh；Node 與原生依賴需求 | scripts/stage-local-preview.sh、建置及封存驗證腳本、Homebrew 相關流程 | 整理一致的安裝入口與平台／依賴預檢，明確區分開發、Preview 與正式安裝 |
| P13.2 設定 | CLI 與環境變數、docs/configuration.md、setup --dry-run/--uninstall、各 MCP client adapter | init、profiles list/add/edit/samples、doctor、YAML 與 flags > env > YAML > defaults | 驗證跨專案設定對接與有效值來源，盤點既有設定的相容遷移及備份復原缺口 |
| P13.3 服務 | src/index.ts 的 headless/stdio/socket、src/transport/socket.ts；由外部程序啟動 | run、health、runtimes create/connect/status/stop；runtimes 管理本機 runtime alias | 確認服務管理責任與目標平台，補足明確授權的安裝、狀態、停止與恢復操作契約 |
| P13.4 診斷 | execute/getExecution、systemInfo、工具統計與執行生命週期 | doctor --explain、health、/healthz、/readyz、請求與路由日誌 | 補足跨程序故障定位與關聯說明，驗證診斷輸出可供操作員辨識且不洩漏憑證 |
| P13.5 升降版 | stage-preview、來源與 SHA 驗證、隔離 smoke | stage-local-preview、preview-ops-smoke、隔離版本切換；L7 另有受保護回退機制 | 將已驗證的雙版本流程與適用的服務啟用／失敗復原契約銜接，保留設定及版本來源 |
| P13.6 首次使用 | setup 偵測 client、dry-run、安裝／移除 MCP entry | init 產生 profile、doctor 建議、profiles samples | 整合兩案首次使用步驟與可行動錯誤訊息，覆蓋缺依賴與設定衝突 |
| P13.7 驗收 | P12.4–P12.6 乾淨建置、來源驗證及隔離 smoke | P12.4–P12.6 雙版本隔離切換及本機 proxy 驗收 | 只驗證 P13 新增操作的乾淨環境端對端流程與失敗復原，彙整未完成平台門檻 |

## 開發與驗收計畫

### P13.1 安裝入口

先確認各專案既有 staging、套件及平台支援範圍，建立共用操作說明與依賴預檢契約。沿用現有產物驗證，不重寫建置系統。
- 驗收以空目錄安裝、缺 Node／原生工具鏈、錯誤產物及重複執行覆蓋。失敗不覆寫既有版本；輸出明確的下一步。

### P13.2 設定與遷移

列出 Toolkit CLI／環境設定及 Tunnel profile 的對應、優先順序與來源。先以既有 setup、init、doctor 驗證，再補齊必要的相容遷移與備份策略。
- 驗收覆蓋既有設定保留、衝突拒絕、遷移失敗復原、機密參照不明文輸出；dry-run 不寫入。

### P13.3 服務生命週期

釐清 MCP stdio、socket 與 Tunnel daemon 各自的擁有者。以已確認的目標平台設計操作入口，沿用既有 run、health 與 runtime 管理能力。正式服務操作須另行授權。
- 在隔離服務管理環境驗收安裝、重複啟動、狀態、停止與故障後恢復。不得停止非本次管理的程序。

### P13.4 診斷

盤點既有 request ID、execution ID、健康與就緒狀態，補足跨專案的關聯查詢或操作指引，優先使用現有日誌欄位。
- 以配置錯誤、上游不可用及背景執行案例驗證故障定位；輸出遮蔽敏感值並清楚區分健康與就緒。

### P13.5 升降版

沿用 P12 的來源驗證、獨立目錄與雙版本 smoke。將切換順序、設定備份、失敗復原與服務擁有權寫成可驗證契約；L7 受保護回退機制先評估適用性。
- 隔離驗收成功升降版、校驗失敗、啟動失敗與設定復原，保留上一版本及證據。正式切換需獨立授權。

### P13.6 首次使用

整合現有 setup、init、doctor 與啟動命令，提供符合所選安裝方式的步驟和錯誤修復提示。
- 以無既有設定與已有設定兩種情境驗證；可完成本機 MCP initialize、工具列舉與無害請求，重跑不破壞使用者設定。

### P13.7 產品驗收

在隔離環境串接新增流程，驗證安裝、設定、啟停、診斷與升降版，保存命令、版本、退出碼、時間與 SHA-256 清單。
- 沿用已通過的 P12 證據，不重跑無變更的專項。平台原生、Hosted Control Plane 與 CI 未取得結果者標記 DEFERRED，queued／skipped 不計 PASS。

## 邊界與順序

依序完成安裝、設定、服務、診斷、升降版、首次使用及整合驗收。平台與服務管理器支援範圍須於對應階段確認，未驗證的平台不宣稱支援。P12 的候選產物、隔離驗收與 CI 待辦保持原狀。不得因本機驗收通過而自動發行或啟用正式服務。

## 審查索引

| 面向 | Terminal Toolkit | Tunnel Client |
| --- | --- | --- |
| CLI 與設定 | src/index.ts、src/setup/index.ts、src/setup/clients.ts、src/setup/configFile.ts、docs/configuration.md | cmd/client/root_command.go、init_command.go、profiles_command.go、admin_profiles_command.go、pkg/config、docs/configuration.md |
| 服務與診斷 | src/transport/index.ts、socket.ts、src/runtime/manager.ts、registry.ts、deadline.ts；socket 路徑可由 TERMINAL_TOOLKIT_SOCKET 設定 | cmd/client/run_command.go、doctor_command.go、health_command.go、runtimes_command.go、pkg/runtimecli/effective_config.go |
| 安裝與版本 | package.json、package-lock.json、scripts/package-preview.sh、stage-preview.sh、preview-provenance.py、check-preview-readiness.sh | scripts/build-local-preview.sh、stage-local-preview.sh、verify-local-preview.py、check-preview-readiness.sh、generate_homebrew_formula.sh、publish_homebrew_formula.sh |
| 已有驗收 | scripts/preview-ops-smoke.py、docs/preview-operations.md、docs/evidence/p12-6 | scripts/preview-ops-smoke.py、docs/preview-operations.md、docs/evidence/p12-6 |
| 規劃與限制 | ROADMAP.md、NOTE.md、docs/preview-release-readiness.md | ROADMAP.md、NOTE.md、docs/preview-release-readiness.md、scripts/rollback_transaction.py、protected_rollback.py |

Toolkit setup 支援已偵測的 MCP client 設定與指定 client；服務由 MCP client 或 socket 啟動模式管理。Tunnel 的 runtimes connect/stop 管理本機 alias 的 runtime，rm 只移除本機 metadata，不能視為通用 OS 服務安裝器。health 可探測既有 daemon 的 healthz/readyz，doctor 的設定驗證不能取代執行中的健康檢查。

Preview staging 僅寫入新目錄，驗證來源與 SHA 後保留舊版。雙版本 smoke 以獨立程序切換，未驗證正式服務切換或 Hosted Control Plane。L7 rollback 程式屬獨立的受保護交易契約，其部署適用性需先評估。CLI 的 effective-config 可協助檢查 Tunnel 有效設定，驗收時應避免輸出秘密值。
