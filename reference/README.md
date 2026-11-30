# 原版资料（只给测试用，不进生产镜像）

## v13/：黄总用 WorkBuddy 做的原版「出差报销小助手」v13

只沿用业务规则和模板，不沿用代码。测试（PR3 起的黄金样本比对）直接导入 `v13/server/server.py`，用临时 SQLite 跑它的结算函数出一份「原版结果」，和新代码的结果逐格比对。

- `server/server.py`：服务器版（Flask + SQLite）。
- `server/科希家报销单模板.xlsx`、`mobile/科希家报销单模板.xlsx`：主报销单模板（两份字节相同）。生产用的模板在仓库根目录 `templates/`，也是同一份。
- `mobile/index.html`：手机版（纯前端，IndexedDB）。zip 里附件的文件名取手机版的写法（plan.md D3）。
- `整体思路说明.md`、`server/部署说明.md`：原版的说明文档。
- `SHA256SUMS`：和原始文件逐字节一致（`cd reference/v13 && shasum -a 256 -c SHA256SUMS`），`server/tests/test_reference.py` 在 CI 里核对。

## car/：车补单样例

`员工车补费用报销单_样例.docx` 是黄总发来的样例（原文件 sha256 `d73981a21ae58f87c2894e676182610c6dbb0539f0c3e8ed485d59b3854326df`）。
**因为仓库是公开的，入库前做了脱敏**：`word/document.xml` 里的报销人姓名换成「张三」（两处）、联系电话换成「13800000000」，`docProps/core.xml` 的作者和最后修改人清空。其余部件和文字逐字节不变。PR4 由它整理出带占位符的模板 `templates/车补报销单模板.docx`，并拿它当车补单的黄金样本。
