# P13 本機產品化驗收與交付門檻

更新：2026-12-24（台北）。適用 Terminal Toolkit 與 Tunnel Client。

## 狀態

**Linux arm64 隔離產品功能驗收 PASS_LOCAL。Production NO-GO。**

2026-12-23 已完成審查及 Git 推送，Terminal Toolkit `main` = `e68719a7a71fb037d2e3acb1b239e48b3ffae256`、Tunnel Client `master` = `a4ea7ad003395e0688e8f34102636fd490b48ee6`，遠端 SHA 均核對。2026-12-24 本機產品化階段正式結案，剩餘正式候選／外部驗收移至 ROADMAP 的 MVP Release Readiness；不阻塞無關主線功能。未建立新正式候選或發行；P12 Preview 候選維持 Toolkit 0.7.1-preview.4、Tunnel 0.0.24-preview.2。兩份 Tunnel 獨立測試執行檔不是新發行候選。

## 分階段驗收

| 階段 | 本機成果 | 待驗收限制 |
|---|---|---|
| P13.1 | 安裝／依賴預檢、乾淨安裝、錯誤產物及重跑不覆寫 | 原同步測試未留完整日誌；跨平台與正式安裝未驗 |
| P13.2 | 合成配置、預檢、備份、衝突拒絕；Toolkit 4/4、Tunnel 26/26 | 真實配置遷移、跨程序同時寫入、跨平台 |
| P13.3 | 隔離狀態、啟停、重複拒絕、自有程序手動恢復 | 正式 daemon、服務管理器及完整產品環境 |
| P13.4 | 離線診斷、合成關聯、機密遮蔽與輸出限制 | 真實端到端關聯、跨平台 |
| P13.5 | 隔離版本切換與失敗復原、設定逐位元組保留 | Toolkit 舊版 clean-commit 來源、正式受保護回退、作業遷移及跨平台 |
| P13.6 | 首次/既有設定、重跑不破壞、修復與本機 MCP 無害驗收 | GUI、Hosted Control Plane、正式 tunnel、跨平台 |
| P13.7 | 跨階段隔離整合功能；14 份先前證據清單、35 個程式／測試來源核對；當前 Tunnel 固定來源獨立建置 | 歷史雜湊差異原因不明；完整產品候選及環境驗收未完成 |

P13.7 兩次獨立 Tunnel 測試建置使用同一正式來源目錄、各自空白快取和既有離線依賴。Go 1.27.5、Linux arm64、GCC 11.4.0，退出碼皆 0，兩份 36,080,183 bytes，SHA-256、Build ID、metadata 與逐位元組比對一致：

`336fe5e8d602d6e508872df0ccc445b8153a0427790d856a678c95c4fd813806`

此結果確認目前來源的同主機、固定工具鏈與離線依賴條件下可重現；P13.6 缺少完整歷史輸入及二進位 metadata，不能反推 P13.6/P13.7 雜湊差異的根因。

### 22:25 封裝準備補充（PASS_LOCAL / DEFERRED）

2026-12-23 22:25 本機封裝準備：Toolkit WIP npm 封裝／離線安裝／CLI 版本通過；鎖檔演練 215 筆實際依賴吻合、10 筆其他平台選用依賴。一般離線 npm 安裝 213 筆不同依賴組合中 25 筆超出來源鎖檔，正式封裝必須沿用鎖檔流程。Tunnel 既有 A/B 產物與 3,084 筆建置輸入核對通過；兩案拒絕未提交來源與不完整產物；Tunnel 正式 ZIP／離線安裝仍 DEFERRED。未修改原始碼、提交、推送、觸發 CI 或操作正式服務。

證據：`/tmp/p13-pack.O1PSIPdN/`，74 項校驗；SHA256SUMS SHA-256 `facff3581f1e7658f5c3f8b9f361a1be3a1948ccc8bff874e1c2f1833896d071`。正式候選仍須核准乾淨提交與版本、配套 cloudflared 及 SPDX SBOM、跨平台、簽署、回退及實際服務驗收；不可將 WIP tgz 稱為正式候選。

## 證據

- P13.2：`/tmp/p13-2-evidence.DD4hzKLI/`
- P13.3：`/tmp/p133.3qc6skbu/evidence/`
- P13.4：`/tmp/p134.kL6IT60W/evidence/`
- P13.5：`/tmp/p135.dmRwXX2k/evidence/`
- P13.6：`/tmp/p136.DBcMf8bt/evidence/`
- P13.7 整合：`/tmp/p137.EMHeJgve/evidence/`，manifest SHA-256 `89f455169b375bf04700e0607f20883a072667d236098f843c94d806383fbe65`
- P13.7 歷史比對：`/tmp/p137-compare.EanY1xDu/`，manifest SHA-256 `c4ac2a7d1f2caf4f2e885dd75b54a799e0271146dcbbbdff167f5d96424c5407`
- Tunnel 獨立建置：`/tmp/tunnel-repro.4VeuLmU5/`，61 份證據及兩測試產物，manifest SHA-256 `50cafe38d3c6a693c39fa70041472a3be4b21f7608e8eca6b985d9790b7f8cd1`

上述證據需保留，不能在清理暫存時刪除。P12 既有候選及驗收證據不以本輪測試覆寫。

## 後續交付門檻

- 最終變更審查、原始提交及 Git 推送已完成，保存既有證據；另行核准候選版本及完整來源可驗證候選、固定配套產物與正式封裝。不可把工作樹測試二進位誤認為發行候選。
- 補齊跨平台、CI 及受支援的正式服務管理器驗收；queued、skipped、deferred 均不算 PASS。
- 依正式授權流程與完整產品環境完成 Hosted Control Plane、真實服務、受保護回退、作業遷移等驗收。未完成前不擅自變更正式安裝、配置或服務。
- 歷史 Tunnel 雜湊差異及 Toolkit 舊版來源證據缺口保留；當前兩次一致的建置不抹除舊證據限制。
- 正式發行與部署須另行核准。Production NO-GO。
