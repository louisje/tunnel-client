# NOTE

記錄正在進行及最近完成的開發事項，供進度掌握與接續開發之用。隨開發進程即時滾動更新，主動淘汰過時資訊，不作永久流水帳；歷史由 Git 保存。未來規劃見 [ROADMAP.md](ROADMAP.md)，維護方式見 [Development workflow](docs/development-workflow.md)。

## In Progress

- Upstream v0.0.23 (72a7169): isolated worktree sync/upstream-v0.0.23, merge uncommitted. Full Go regression passed after removing inherited LOG_LEVEL/LOG_FORMAT; five CLI cross-builds passed. Six core packages passed uncached race tests. Fork release workflow separates merge and publish, builds archives before pushing master, and resumes from an existing compatible tag. Local state and Homebrew script tests passed; final state tests cover divergent or absent local tags and draft/prerelease rejection. Publication is restricted to louisje/tunnel-client master; remote tags are authoritative and never force-updated; hosted workflow and cross-platform runtime acceptance remain unverified. No push, release or service restart.

## Recently Completed

- Response timeout warning（`62e43a6`）：兩端相關測試通過；初版正式服務已重啟，基本功能驗測正常。未刻意觸發上游逾時，正式預警時序尚未實機驗證。詳見 [預警協定](docs/response-timeout-warning.md)。

- v0.0.23 published at 39588b9; fork release and binary build passed. Upstream release catalog check failed and Homebrew runner was cancelled before steps. Local follow-up restricts upstream jobs and adds optional scoped push token with fail-closed fallback; hosted verification and token configuration remain pending.

- Split fork publication into read-only prepare and isolated publish jobs; local bundle validation and fallback tests passed. Configure master-only upstream-sync environment and validate hosted workflow before enabling PAT.
