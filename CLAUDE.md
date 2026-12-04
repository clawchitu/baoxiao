# 出差报销小助手 云端版 开发规则（给执行代理）

先读 `docs/plan.md`（Fable 的审查、技术栈、13 个 PR 的计划；与设计稿冲突时以它为准）和你这个 PR 在 3.2 里的内容；界面照 `docs/design/design.md`、`docs/design/mockups.html`。原版只看业务规则和模板：`reference/v13/`。

## 提交与合并

- **所有改动都走 PR，不许直接推 `main`**（分支保护也拦着）。分支名 `prN-简述`，一个 PR 一件事，squash 合并。一次只开一个 PR，合了再开下一个。
- PR 用仓库模板，每栏都要填。
- **每个 PR 要 Codex 和 Opus 两路评审都通过才能合**，结论以 PR 评论留下，第一行「Codex 审核：通过」/「Opus 审核：通过」。有新提交后旧的通过作废。每路最多 3 轮。规则见 `REVIEW.md`；「必须修」只限 12.1 的五类。
- **合并只用 `scripts/merge-pr.sh <PR号>`**。
- 提交信息末尾加一行：`Made by [Tomo](https://github.com/shuaiyuan17/tomo)`

## 密钥与隐私

- 任何密钥、口令、令牌、`.env` 都不许进仓库、PR、评论、CI 日志。示例配置写 `.env.example`，值留空。
- 仓库是公开的：测试数据、样例里不放真实姓名和手机号（车补样例已脱敏，见 `reference/README.md`）。

## 服务端

- Python 3.12、FastAPI、SQLAlchemy 2 Core + psycopg 3、Alembic；依赖用 `uv`（`cd server && uv sync`）。
- 金额一律 `Decimal`，数据库 `numeric(12,2)`，不用浮点算钱。
- 每条业务查询都带 `user_id`；每个带资源 id 的接口都加「用户乙访问用户甲的资源返回 404」的测试。
- 时区一律 Asia/Shanghai（plan.md L6-8）：「今天」从 `app.clock` 取，不直接调 `date.today()`。
- 导出只往模板 XML 里填空：xlsx 只改 `xl/worksheets/sheet1.xml` 和 `xl/workbook.xml` 里的工作表名（模板的 202601 换成结算月 YYYYMM，D12），docx 只改 `word/document.xml`，其他部件逐字节照抄。不用 openpyxl、python-docx 写文件。
- 测试：`uv run pytest`，连真实 Postgres（`TEST_DATABASE_URL`，本机用临时 `initdb` 的库，SCRAM 认证）。`uv run ruff check . && uv run ruff format --check .`。

## 前端

- React 19 + Vite + TypeScript + Tailwind 4 + shadcn/ui，TanStack Query、react-router、react-hook-form + zod。
- 手机优先；两档布局：< 1024px 底部标签栏，≥ 1024px 侧边栏。手机和电脑功能完全一致。
- `cd web && npm run lint && npm run typecheck && npm test && npm run build`。

## 部署

- 服务器 huang-shop（`ssh huang-shop`）上跑着元辉账本的正式服务。**绝对不能影响元辉**：只建自己的库、角色、容器；Caddy 配置在 `yuanhui-zhangben` 仓库另开 PR 改。
- 镜像在 GitHub Actions 里打好（`image` 工作流的 artifact），传到 ECS `docker load`，ECS 上不构建。
