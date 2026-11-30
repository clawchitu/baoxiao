# 部署运维手册

## 布局

- ECS：huang-shop（`ssh huang-shop`，阿里云上海 2C2G，47.117.184.253）。**上面跑着元辉账本的正式服务，本项目只动自己的东西。**
- `/opt/baoxiao/{compose.yml,.env,current-tag,prev/,incoming/}`（目录 700，`.env` 600），附件 `/data/baoxiao/files`（属主 1000）。
- compose 项目 `baoxiao`，一个容器 `app`（`local/baoxiao/app:<40 位提交号>`），内存上限 256 MB（不许 swap），不映射端口。
- 网络：接入元辉的 `yuanhui_edge`（固定 172.30.0.4；元辉 caddy 是 172.30.0.2、api 是 .3，动态地址只在 .128/25）和 `yuanhui_db`（internal）。两个网络是元辉 compose 建的，这里 `external: true`。
- 数据库：元辉 Postgres 16 实例（容器 `yuanhui-postgres-1`，`yuanhui_db` 上的别名 `postgres`）里的库 `baoxiao`、角色 `baoxiao`（非超级用户）。`PUBLIC` 对 `yuanhui`、`baoxiao`、`postgres` 三个库的 CONNECT 已收回，`baoxiao` 角色连不了元辉的库。
- 反代：元辉的 Caddy（`yuanhui-zhangben` 仓库 `deploy/Caddyfile.ip` 里的 `baoxiao.yuanhuishop.cn` 站点）→ `172.30.0.4:8000`，请求体上限 20 MB，Let's Encrypt 证书自动续期。Caddy 只加 HSTS、nosniff 等通用头，CSP 等由应用自己给（`server/app/main.py`），以后改 CSP 不用动元辉仓库。改 Caddy 配置要在元辉仓库开 PR，按它的 `docs/runbook.md` 发布（「只改了 Caddyfile：用当前标签再跑一次 deploy.sh」）。
- DNS：黄总阿里云账号 1776699878997935 的云解析，`baoxiao` A → 47.117.184.253，TTL 600，RecordId `2127271013019900928`（11/29 加）。用 `~/.tomo/workspace/projects/huang_shop/ops/ali.sh`（显式传 key）。
- OSS：同一账号 `baoxiao-backup` 桶（上海，私有）。`tmp/` 前缀是发布时传镜像用的，生命周期 1 天自动删；PR12 起放备份。

## 首次部署

1. `ssh huang-shop 'bash -s' < deploy/bootstrap-ecs.sh`：建目录、在 ECS 上生成 `.env` 口令（不经过本机）、建库和角色、收回 PUBLIC 的 CONNECT。幂等，可重跑。
2. 发布（见下）。发布时 `remote-deploy.sh` 会跑 `python -m app.cli migrate`（Alembic `upgrade head`，已是最新时输出「没有新的迁移」）。
3. 首次建管理员（首批用户名单到了再做，PR12）：
   ```bash
   ssh huang-shop 'docker compose -p baoxiao -f /opt/baoxiao/compose.yml --project-directory /opt/baoxiao --env-file /opt/baoxiao/.env run --rm migrate python -m app.cli create-admin --phone <11 位手机号> --name <姓名>'
   ```
   终端里打印一次性设置密码链接（7 天有效、只能用一次、只显示这一次，库里只存哈希），通过微信发给本人。其他成员由管理员在「我的 → 成员管理」里建。
   链接丢了或过期：同样的命令把 `create-admin --phone … --name …` 换成 `reset-link --phone …`，出一条新链接，旧的作废。

## 高德 Key（记车补的「高德算」）

- 用高德开放平台的 **Web 服务** 类型 Key（不是 JS API 的 Key）。只放在 ECS 的 `/opt/baoxiao/.env` 里：`AMAP_KEY=<Key>`（`.env` 权限 600；`compose.yml` 已经把 `AMAP_KEY` 透传给容器）。不进仓库、不进 PR、不进日志；应用打日志时会把 URL 里的 key 抹成 `***`，前端只拿到「有没有开」的开关（`GET /api/config`）。
- 没配（或留空）时前端不显示「高德算」按钮，车补照常手填公里数。
- 改了 `.env` 后要重建容器才生效：`ssh huang-shop 'docker compose -p baoxiao -f /opt/baoxiao/compose.yml --project-directory /opt/baoxiao --env-file /opt/baoxiao/.env up -d app'`。
- 由把关人在 PR-C 合并后放，开发代理不改服务器上的 `.env`。
- 测试不真调高德，用 `server/tests/fixtures/amap/` 里录好的响应；要重录见 `server/tests/tools/record_amap.py`（Key 只经环境变量传入，录完检查文件里没有 Key）。

## 发布

- 镜像：`image` 工作流在 main 的每次 push 上传 artifact `baoxiao-image-<提交号>`（保留 7 天）；分支上要先验证可以手动触发：`gh workflow run image.yml --ref <分支>`。
- `deploy/deploy.sh <40 位提交号>`（dry-run）→ 加 `--execute`。默认只发 `origin/main` 上的提交；合并前在 ECS 上验证分支加 `--allow-branch`。脚本：下载 artifact 并校验 sha256 → 开 `baoxiao-backup` 的传输加速 → 本机经加速域名上传到 `tmp/` → 生成 10 分钟有效的内网签名链接 → ECS curl 下载、校验 sha256 → 传 `compose.yml`、`remote-deploy.sh` → ECS 上 `remote-deploy.sh`（docker load → 备份配置到 `prev/` → 换 `APP_IMAGE` → `python -m app.cli migrate` → `up -d` → 探 `/healthz`，任何一步失败自动回到上一个版本）→ 删 OSS 对象、关传输加速（失败也会关）→ `deploy/smoke.sh`。
- 退出码（remote-deploy.sh）：0 成功；1 失败已回滚；2 参数或 `.env` 不对，什么都没动；3 回滚也失败，需人工。deploy.sh 另有 4：ECS 上发布成功但公网冒烟没过（不自动回滚，按提示手工回滚）。
- 阿里云密钥只写进本机临时目录里的 ossutil 配置文件（600），不上命令行；签名链接经 stdin 交给 ECS 上的 curl（`-K -`）。
- 跨境直传（scp）只有几十 KB/s，不要用；只有几 KB 的 compose.yml 和脚本走 ssh。

## 回滚

- 用上一个提交号再跑一次 `deploy/deploy.sh <提交号> --execute`（artifact 过期了先 `gh workflow run image.yml --ref <那个提交的分支或标签>` 重打）。ECS 上留着最近 4 个镜像。
- 数据库迁移只做向后兼容的改动（加表、加列），回滚不动库。
- 第一个迁移 `0001`（建全部表）的 `downgrade` 会删掉全部表，只在还没有正式数据时用（`docker compose … run --rm migrate python -c "from alembic import command; from app.cli import alembic_config; command.downgrade(alembic_config(), 'base')"`）；上线后不要跑。

## 冒烟

`deploy/smoke.sh`：baoxiao 的 `/healthz`、首页、证书公开受信任、HTTP 308 到 HTTPS、HSTS、未知接口 404；元辉 `api.yuanhuishop.cn` 的 `/healthz`、`/v1/config` 照常。

## 看状态

- `ssh huang-shop 'cd /opt/baoxiao && docker compose -p baoxiao ps && docker stats --no-stream baoxiao-app-1 && cat current-tag && free -m'`
- 日志：`ssh huang-shop 'docker logs --tail 100 baoxiao-app-1'`
