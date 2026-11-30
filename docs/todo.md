# 待办表

评审里「范围外」「建议改不了」的条目、真机发现但不阻塞的问题记在这里。格式：来源（PR 号、意见编号）— 内容 — 状态。

| 来源 | 内容 | 状态 |
| --- | --- | --- |
| PR3 自审 | xlsx 文字里出现 `_x0041_` 这种写法时 Excel 会按 OOXML 转义把它读成别的字（原版同样没处理）。要处理就把 `_x` 写成 `_x005F_x`，和原版会有差异，先不动 | 待定 |
| PR #5（PR-A）Opus 第 1 轮建议 4 | 主键全局唯一：PR-B 起客户端自带 id 的接口（记账、行程、附件）判重按 `(user_id, id)`，并加「乙用甲已有的 id 提交」的用例（不能覆盖或探测甲的数据） | PR-B 已做：记账、附件、行程都用客户端 id，按 `(user_id, id)` 判重（行程是 PR #6 Opus 第 1 轮建议 1 补上的）；`test_entries.py::test_client_id_of_other_users_entry_conflicts_without_leaking`、`test_attachments.py::test_attachment_isolation`、`test_trips.py::test_same_trip_id_twice_creates_one_trip`、`test_trips.py::test_trip_id_of_other_user_conflicts_without_leaking` |
| PR-C（PR13 验收） | 高德录制：只写「无锡」「上海」时高德取两个市中心（市政府 → 人民广场），驾车单程 131.4 公里、往返 263，不在 plan.md PR13 写的 270–290；写成「无锡市 → 上海市浦东新区」是 138.1 / 276，测试按这一对验收。样例的 279 应是具体地址。把关人 11/30 定：263 是高德的正确结果，接受；270–290 用浦东新区这一对验收 | 已定：用户可填到区或具体地址，公里数可手改 |
| PR #7（PR-C）Codex 第 2 轮建议 | 高德两个工作线程都忙时，超时的请求还在排队、之后照样发出去 | PR-E 已做：超时先 `cancel()` 排队中的任务；`test_amap.py::test_open_timeout_while_queued_cancels_request` |
| PR #8（PR-D）Opus 建议 1 | 生成提交时连接断了（服务端其实已提交），兜底分支会删掉存档行指着的文件 | PR-E 已做：失败后按存档 id 查一次，存档行用到的文件不删，查不了就都不删；`test_settle.py::test_commit_error_after_server_committed_keeps_files`、`test_failure_and_db_unreachable_keeps_files` |
| PR #8（PR-D）Opus 建议 2 | iOS 主屏独立窗口里下载走带登录的地址，Safari 那边没会话 | PR-E 已做：独立窗口里结果页先建好每个文件的免登录链接 `/d/<令牌>`，下载按钮直接链它（23 小时换一次）；`web/e2e/pre-launch.spec.ts`；真机清单加了一行 |
| PR #8（PR-D）Opus 建议 3 | 生成出错后改了备注再点，同一个 id 拿回旧备注那版 | PR-E 已做：记下这个 id 提交过的备注，变了就换新 id（结算页、重新生成都是）；`web/src/lib/attempt.test.ts`、`web/e2e/pre-launch.spec.ts` |
| PR #8（PR-D）Opus 建议 4 | 「重新生成」的车补标准提示看旧存档有没有车补单 | PR-E 已做：打开确认框时取这个月的预览，按 `car` 判断、用预览里的标准；`web/e2e/pre-launch.spec.ts` |
| PR #8（PR-D）Opus 建议 5 | zip 里导航截图文件名可能超过 255 字节 | PR-E 已做：单个文件名按 UTF-8 字节截到 200，起终点各留一半、不切半个字；`test_package.py`、`test_settle.py::test_long_places_nav_name_fits_200_bytes` |
| PR #8（PR-D）Codex 建议 | 文件参数 `xlsx\d+` 只认到 xlsx99 | PR-E 已做：不限位数；`test_settle.py::test_file_param_has_no_sheet_limit` |
| PR #8（PR-D）Opus 细节 1 | `test_settle_memory.py` 文档还写 ru_maxrss | PR-E 已做：改成 VmHWM（macOS 才用 ru_maxrss） |
| PR #9（PR-F）Opus 建议 1 | 结算页加了「统计」后 390 宽标题挤成两行 | PR-E 已做：手机上「统计」只留图标（aria-label）；`web/e2e/settle.spec.ts` 量标题高度 |
| PR #9（PR-F）Opus 建议 2 | 柱上金额 1000–1500 元都写「0.1万」 | PR-E 已做：手机两位有效数字（1.3千、1.2万），电脑写整数元；`web/src/lib/stats.test.ts`、`web/e2e/stats.spec.ts` |
| PR #9（PR-F）Opus 建议 3 | 随机对账只比了统计和结算预览，没比存档 | PR-E 已做：每个能生成的月真生成存档，统计和 `settlements.totals` 逐项相等；`test_stats.py::test_random_stats_match_generated_archives` |
| PR #9（PR-F）Opus 细节 1 | 统计页 390 宽月份标签「10月11月12月」贴在一起 | PR-E 已做：手机上只写数字，电脑带「月」 |
