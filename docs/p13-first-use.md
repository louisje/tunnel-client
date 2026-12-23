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
