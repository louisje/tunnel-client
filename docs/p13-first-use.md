# P13 首次使用與修復（本機 Preview）

> 2026-12-23：Linux arm64 合成設定隔離驗收通過。Production NO-GO。真實 tunnel、Hosted Control Plane、跨平台和完整產品環境仍待驗收。

## 使用前

- 依 [Preview operations](preview-operations.md) 核對候選來源、版本及 SHA-256；正式安裝／服務啟用另行核准。
- 使用明確選定的私有設定目錄與已授權的設定參照；測試不要求輸出或使用真實機密。
- 先 dry-run，之後僅在操作者確認目的與影響時建立設定。既有同名 profile 不覆寫。

## 本機設定及預檢

1. 確認 Toolkit 已依其 P13 首次使用流程完成隔離設定，stdio 由 MCP client 管理。
2. 在合成 profile 目錄使用 `init --dry-run` 核對設定內容；確認後才在指定隔離目錄建立 profile。用 `init --help` 查看參數。正式服務與連線不屬此次驗收。
3. 在同一設定目錄執行唯讀診斷，例如：

```sh
tunnel-client doctor --profile demo --profile-dir "$PROFILE_DIR" --explain
tunnel-client doctor --profile demo --profile-dir "$PROFILE_DIR" --json
```

以合成且無敏感內容的 metadata 測試離線 `diagnose doctor` 摘要。有效設定診斷支援既有 `--effective-config`；本輪驗證診斷後退出，未啟動 tunnel。一般設定 CLI > env > YAML > default；具名 profile 或 profile-file 已定義值優先於一般 env，CLI 仍優先。

## 非阻塞式 MCP：本機診斷及操作判定

CLI 的健康、就緒與作業結果是不同訊號。`doctor` 僅協助核對本機設定與相依性，不能以本機 doctor 通過推論 hosted tunnel 或正式服務已就緒。先確認使用的是核對過版本、指定的 profile 與同一私有設定目錄。只在目前授權的環境進行操作，不改動其他服務。

| 情況 | 建議 |
|---|---|
| 本機 doctor 正常，但作業尚未完成 | 按原作業狀態判斷；健康訊號不是完成結果。 |
| 等待期限已過或連線回應不確定 | 先查閱原作業是否仍存在與終態；不要重複送出具副作用的請求。 |
| 取消待確認 | 取消中不等於已停止；未確認終態前不要宣告取消成功。 |
| 失敗或狀態不明 | 保留正常診斷摘要與時間、版本，依現有修復說明核對問題，不以放寬權限或重啟正式服務代替診斷。 |
| 設定或依賴不符 | 檢查已選的 profile、版本與缺失項目；保留原設定與備份。 |

離線診斷摘要採白名單欄位；提交問題時優先附上不含私密資料的分類、時間、版本和已遮蔽摘要，不分享原始 request ID、endpoint body、機密或設定原文。2026-12-24 本機合成診斷與 CLI package 驗收通過，正式使用者介面、Hosted Control Plane、跨平台及真實服務仍待獨立驗收。序列化預設及既有安全界線不變。

## 修復

| 狀況 | 處理 |
|---|---|
| 同名 profile 已存在 | 保留原檔及備份，使用唯讀 doctor 核對，不強制覆寫。 |
| Toolkit 執行檔缺失 | 核對候選安裝位置、實際版本及相依預檢，再重新執行 doctor。 |
| 指定設定參照缺失 | 核對 profile 及私有設定目錄；勿輸出憑證內容。 |
| 含空格或引號的自訂目錄 | 以正確 shell 引號傳入，建立與後續診斷必須沿用同目錄。 |
| 設定需復原 | 依既有受支援備份流程恢復至新檔，不直接覆寫現有設定。 |

## 驗收及限制

空白及既有合成設定、dry-run 不寫入、備份保留、缺執行檔/設定參照修復、自訂目錄一致性、Go 四項專項均通過。跨案本機 Toolkit MCP initialize、35 個工具列舉、無害請求及 EOF 正常停止通過；不是實際 tunnel 驗收。證據 `/tmp/p136.DBcMf8bt/evidence/`，manifest SHA-256 `ed6999b147a043ab60e4f3f6ea254e2547ecbfda0ec4ce9c67c240a15199111c`。沒有正式服務操作或實際設定變更。

## 目前候選的本機交付限制

Tunnel preview.3 來源為 `20daec98fee207da3c842d3dece07eb7cf2df874`，binary SHA-256 `8a96ae1937385243dbcad0a59fe04382a2c627a8629e2597e5a805a7f1e3c39a`。官方 client release-shaped SBOM verifier 對本機 unsigned staging 正向 exit 0；隔離副本改動 binary 後負向 exit 1。sidecar `/tmp/tunnel-client-0.0.24-preview.3-linux-arm64.spdx.json` SHA-256 `1fbdc1efdf5d66cce93e1c2bed3ca879753328bc30bab5ccd7bf0df5716c8358`。官方 P12 `preview_transition_test.py` 的來源/PINS 常數與 `select()` 硬編碼版本標籤彼此不一致；current preview.3 binary hash 不符合 fixture pin，因此未執行。既有 `.2→.3` pointer rehearsal 不等於服務或設定遷移。Evidence index `/tmp/p15-local-candidate-evidence.json` SHA-256 `22e53a91d83b234953c1395e96b8717aaeebc797561dd152ee877766d2f78164`。外部簽署、CI、其他平台、Hosted Control Plane 及真實 tunnel 仍 DEFERRED，Production NO-GO。
