# 待办表

评审里「范围外」「建议改不了」的条目、真机发现但不阻塞的问题记在这里。格式：来源（PR 号、意见编号）— 内容 — 状态。

| 来源 | 内容 | 状态 |
| --- | --- | --- |
| PR3 自审 | xlsx 文字里出现 `_x0041_` 这种写法时 Excel 会按 OOXML 转义把它读成别的字（原版同样没处理）。要处理就把 `_x` 写成 `_x005F_x`，和原版会有差异，先不动 | 待定 |
| PR #5（PR-A）Opus 第 1 轮建议 4 | 主键全局唯一：PR-B 起客户端自带 id 的接口（记账、行程、附件）判重按 `(user_id, id)`，并加「乙用甲已有的 id 提交」的用例（不能覆盖或探测甲的数据） | PR-B 已做：记账、附件、行程都用客户端 id，按 `(user_id, id)` 判重（行程是 PR #6 Opus 第 1 轮建议 1 补上的）；`test_entries.py::test_client_id_of_other_users_entry_conflicts_without_leaking`、`test_attachments.py::test_attachment_isolation`、`test_trips.py::test_same_trip_id_twice_creates_one_trip`、`test_trips.py::test_trip_id_of_other_user_conflicts_without_leaking` |
| PR-C（PR13 验收） | 高德录制：只写「无锡」「上海」时高德取两个市中心（市政府 → 人民广场），驾车单程 131.4 公里、往返 263，不在 plan.md PR13 写的 270–290；写成「无锡市 → 上海市浦东新区」是 138.1 / 276，测试按这一对验收。样例的 279 应是具体地址。把关人 11/30 定：263 是高德的正确结果，接受；270–290 用浦东新区这一对验收 | 已定：用户可填到区或具体地址，公里数可手改 |
| PR #11（PR-G）Codex 第 1 轮建议 2 | 附件 `invoice_no` 只在 PR-G 之后上传的 PDF/OFD 上有；之前传的发票没有号码，查重查不到它们。要补就写一次性脚本按存储里的文件回填（逐个跑识别，注意内存和耗时） | 待定 |
| PR-W | **待 Codex 补审**：Codex 额度 12/27 12:04（北京时间）才恢复，这个 PR 只有 Opus 评审加 CI 通过就合并。重点看 `server/app/export/xlsx.py` 的 `fit_summary`、`wrapped_lines`、`apply_summary_fit` 和删掉 J25 | 待补审 |
| PR #28（PR-W）Opus 第 1 轮建议 3 | 摘要很多很长、打印续页时，第 2 页起没有表头，地区名只印在合并格正中的那一页。要改就加「打印标题行」（第 1–3 行每页重复） | 待定 |
