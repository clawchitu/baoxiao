# 出差报销小助手 · 云端版

平时在手机上几秒记一笔、拍张发票；月底点一下，服务器按原版规则把「科希家报销单.xlsx」和「车补报销单.docx」填好，连同发票、凭证、导航截图打成 zip，并存档备查。多人各用各的账户。线上地址：https://baoxiao.yuanhuishop.cn

- 计划：`docs/plan.md`；设计稿：`docs/design/`；评审规则：`REVIEW.md`；开发规则：`CLAUDE.md`
- 服务端 `server/`（FastAPI）：`cd server && uv sync && uv run uvicorn app.main:app --reload`
- 前端 `web/`（React + Vite）：`cd web && npm ci && npm run dev`
- 模板 `templates/`；原版资料（只给测试用）`reference/`
