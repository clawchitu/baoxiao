# 部署运维手册

## 布局

- ECS：huang-shop（`ssh huang-shop`，阿里云上海 2C2G，47.117.184.253）。**上面跑着元辉账本的正式服务，本项目只动自己的东西。**
- `/opt/baoxiao/{compose.yml,.env,current-tag,prev/,incoming/}`（目录 700，`.env` 600），附件 `/data/baoxiao/files`（属主 1000）。
- compose 项目 `baoxiao`，一个容器 `app`（`local/baoxiao/app:<40 位提交号>`），内存上限 256 MB（不许 swap），不映射端口。
- 网络：接入元辉的 `yuanhui_edge`（固定 172.30.0.4；元辉 caddy 是 172.30.0.2、api 是 .3，动态地址只在 .128/25）和 `yuanhui_db`（internal）。两个网络是元辉 compose 建的，这里 `external: true`。
- 数据库：元辉 Postgres 16 实例（容器 `yuanhui-postgres-1`，`yuanhui_db` 上的别名 `postgres`）里的库 `baoxiao`、角色 `baoxiao`（非超级用户）。`PUBLIC` 对 `yuanhui`、`baoxiao`、`postgres` 三个库的 CONNECT 已收回，`baoxiao` 角色连不了元辉的库。
- 反代：元辉的 Caddy（`yuanhui-zhangben` 仓库 `deploy/Caddyfile.ip` 里的 `baoxiao.yuanhuishop.cn` 站点）→ `172.30.0.4:8000`，请求体上限 20 MB，Let's Encrypt 证书自动续期。Caddy 只加 HSTS、nosniff 等通用头，CSP 等由应用自己给（`server/app/main.py`），以后改 CSP 不用动元辉仓库。改 Caddy 配置要在元辉仓库开 PR，按它的 `docs/runbook.md` 发布（「只改了 Caddyfile：用当前标签再跑一次 deploy.sh」）。
- DNS：黄总阿里云账号 1776699878997935 的云解析，`baoxiao` A → 47.117.184.253，TTL 600，RecordId `2127271013019900928`（11/29 加）。用 `~/.tomo/workspace/projects/huang_shop/ops/ali.sh`（显式传 key）。
- OSS：同一账号 `baoxiao-backup` 桶（上海，私有）。`tmp/` 前缀是发布时传镜像用的，生命周期 1 天自动删；`db/`、`files/` 放备份（见「备份」）。
- 备份：`/opt/baoxiao/{backup.sh,restore.sh,bin/ossutil,backup-state/}`（root，700）；状态 `/data/baoxiao/backup/status.json`（root，644，只读挂进 app 容器的 `/data/backup`）；定时器 `baoxiao-backup.timer`（每天 03:15 上海时间）。

## 首次部署

1. `ssh huang-shop 'bash -s' < deploy/bootstrap-ecs.sh`：建目录、在 ECS 上生成 `.env` 口令（不经过本机）、建库和角色、收回 PUBLIC 的 CONNECT。幂等，可重跑。
2. 发布（见下）。发布时 `remote-deploy.sh` 会跑 `python -m app.cli migrate`（Alembic `upgrade head`，已是最新时输出「没有新的迁移」）。
3. 首次建管理员（首批用户名单到了再做，PR-E 起）。命令都在 `migrate` 服务里跑（只接 db 网络，带 `DATABASE_URL`、`PUBLIC_ORIGIN`）：
   ```bash
   BX='docker compose -p baoxiao -f /opt/baoxiao/compose.yml --project-directory /opt/baoxiao --env-file /opt/baoxiao/.env run --rm -T migrate python -m app.cli'
   ssh huang-shop "$BX create-admin --phone <11 位手机号> --name <姓名>"   # 建管理员，打印设置密码链接
   ssh huang-shop "$BX reset-link --phone <11 位手机号>"                   # 链接丢了或过期：出一条新的，旧的作废
   ssh huang-shop "$BX list-users"                                         # 列出账号：姓名、手机尾号、角色、状态
   ```
   `create-admin` 在终端里打印一次性设置密码链接 `https://baoxiao.yuanhuishop.cn/set-password#…`（7 天有效、只能用一次、只显示这一次，库里只存哈希），通过微信发给本人。
   普通成员由管理员登录后在「我的 → 成员管理」里建（同样给出设置密码链接）。`list-users` 不打印完整手机号、密码和链接。

## 高德 Key（记车补的「高德算」）

- 用高德开放平台的 **Web 服务** 类型 Key（不是 JS API 的 Key）。只放在 ECS 的 `/opt/baoxiao/.env` 里：`AMAP_KEY=<Key>`（`.env` 权限 600；`compose.yml` 已经把 `AMAP_KEY` 透传给容器）。不进仓库、不进 PR、不进日志；应用打日志时会把 URL 里的 key 抹成 `***`，前端只拿到「有没有开」的开关（`GET /api/config`）。
- 没配（或留空）时前端不显示「高德算」按钮，车补照常手填公里数。
- 改了 `.env` 后要重建容器才生效：`ssh huang-shop 'docker compose -p baoxiao -f /opt/baoxiao/compose.yml --project-directory /opt/baoxiao --env-file /opt/baoxiao/.env up -d app'`。
- 由把关人在 PR-C 合并后放，开发代理不改服务器上的 `.env`。
- 测试不真调高德，用 `server/tests/fixtures/amap/` 里录好的响应；要重录见 `server/tests/tools/record_amap.py`（Key 只经环境变量传入，录完检查文件里没有 Key）。

## 备份（PR-E）

**做什么**（`deploy/backup.sh`，每天 03:15 上海时间由 `baoxiao-backup.timer` 触发，错开元辉的 02:30；和元辉的备份各跑各的）：
- 数据库：用元辉 Postgres 容器同一个镜像（`docker inspect yuanhui-postgres-1` 取，不拉新镜像）起临时容器，只接 `yuanhui_db`，以 `baoxiao` 角色 `pg_dump -Fc baoxiao`（只读这一个库）；口令经 PGPASSFILE 传。导出经管道直接 `openssl enc -aes-256-cbc -pbkdf2 -iter 200000` 加密（口令 `.env` 的 `BACKUP_PASSPHRASE`），明文不落盘；加密后解一遍做 `pg_restore --list` 校验。上传到 `oss://baoxiao-backup/db/YYYY/MM/baoxiao-YYYYMMDD-HHMMSS.dump.enc`。
- 附件和存档：`/data/baoxiao/files` 下存储层的文件（`u/…`，不含 `tmp/`）传到 `oss://baoxiao-backup/files/<同样的相对路径>`，**只增不删**：本机 `/opt/baoxiao/backup-state/uploaded-files.txt` 记着传过的，只传新的（存储里的文件存进去就不改）。原样上传，靠 OSS 服务端加密（SSE-OSS）。删掉的文件 OSS 上照样留着；被覆盖或误删的对象靠 OSS 版本控制找回（下面第 3 步）。
- 走内网 endpoint `oss-cn-shanghai-internal.aliyuncs.com`；ossutil 是官方 2.4.1 静态二进制，脚本下载后校验 sha256（压缩包和本体都校验）放到 `/opt/baoxiao/bin/ossutil`。AK 写进临时配置文件（600），不上命令行、不进日志。
- 每次（成功或失败）原子地写 `/data/baoxiao/backup/status.json`：上次尝试、上次成功、连续失败次数、失败在哪一步、dump 键和大小、附件数、这次新传几个、磁盘剩余百分比（`/data/baoxiao` 和 Docker 数据目录里小的那个）、各表行数（导出前一刻数的，恢复时对照用）。
- 本机另留一份加密的 dump：`/data/baoxiao/backup/local/baoxiao-YYYYMMDD-HHMMSS.dump.enc`（root，600，目录 700），留 14 天，只删这个目录里这个名字的旧文件。**OSS 的 AK 还没填时**（刚上线）只做本机这份、跳过 OSS，`status.json` 记 `"oss":"disabled"`，`/healthz/backup` 照样 200（正文带 `"oss":"disabled"`）；这时附件没有异地备份，AK 尽快填。恢复时把本机文件路径传给 `restore.sh` 即可。
- 不重叠（flock，还在跑就跳过、退出码 2）；一次最多 15 分钟（`TimeoutStartSec=900`，到点记一次失败）。**脚本不删 OSS 上任何东西**。

**上线时把关人做一次**（顺序照做）：
1. 重跑 `ssh huang-shop 'bash -s' < deploy/bootstrap-ecs.sh`：给 `.env` 补上 `BACKUP_PASSPHRASE`（在 ECS 上生成）和两行空的 `BACKUP_OSS_ACCESS_KEY_ID=`、`BACKUP_OSS_ACCESS_KEY_SECRET=`，建 `/data/baoxiao/backup`。幂等，已有的不动。
2. **另存加密口令**（ECS 没了口令也没了，备份就解不开）：`ssh huang-shop "sed -n 's/^BACKUP_PASSPHRASE=//p' /opt/baoxiao/.env"` 的输出存进本机钥匙串（例如 `security add-generic-password -s baoxiao-backup-passphrase -a baoxiao -w`，按提示粘贴），不进仓库、不发聊天。
3. OSS 控制台（`baoxiao-backup` 桶）：
   - 服务端加密：默认加密方式选 **SSE-OSS（AES256）**；
   - **版本控制**：开启（只写的 AK 也能覆盖同名对象，开了能找回旧版本）；
   - 生命周期：`db/` 前缀**保留 60 天**（当前版本 60 天后删，历史版本 60 天后删）；`files/` 不设过期（只有历史版本 60 天后删）；`tmp/` 的 1 天规则保留。
4. 建 RAM 子账号（只给备份用，只开 OpenAPI 访问），授权策略只写：
   ```json
   {"Version": "1", "Statement": [{"Effect": "Allow", "Action": ["oss:PutObject"],
     "Resource": ["acs:oss:*:*:baoxiao-backup/db/*", "acs:oss:*:*:baoxiao-backup/files/*"]}]}
   ```
   备份脚本只发 PUT（不列目录、不读、不删，增量靠本机清单）。AK 放进 `/opt/baoxiao/.env` 的 `BACKUP_OSS_ACCESS_KEY_ID` / `BACKUP_OSS_ACCESS_KEY_SECRET`（ssh 经 stdin 写，不打印）。
5. 发布一次（`deploy/deploy.sh <提交号> --execute`）：`remote-deploy.sh` 把 `backup.sh`、`restore.sh` 装到 `/opt/baoxiao/`，单元文件装到 `/etc/systemd/system/`；app 容器挂上 `/data/baoxiao/backup`。
6. 先手动跑一次看结果：`ssh huang-shop 'systemctl start baoxiao-backup; journalctl -u baoxiao-backup -n 30 --no-pager; cat /data/baoxiao/backup/status.json'`，`curl -s https://baoxiao.yuanhuishop.cn/healthz/backup` 应是 200。
7. 启用定时器：`ssh huang-shop 'systemctl enable --now baoxiao-backup.timer && systemctl list-timers baoxiao-backup.timer'`。
8. 第二天看 OSS 上有当天的 `db/…`，然后做一次恢复演练（下面）。

**恢复**（`deploy/restore.sh`，ECS 上 root 跑；演练和真出事都先恢复到**新库**，绝不覆盖 `baoxiao`）：
```bash
ssh -t huang-shop 'bash /opt/baoxiao/restore.sh db/2026/12/baoxiao-20261201-031500.dump.enc --target-db baoxiao_restore_drill1 --files-to /root/bx-restore-drill1'
```
- 读 OSS 要一把**有读权限**的 AK（`oss:ListObjects`、`oss:GetObject`；备份那把只能写）：脚本在终端里提示输入（不回显），或者事先设 `RESTORE_OSS_ACCESS_KEY_ID` / `RESTORE_OSS_ACCESS_KEY_SECRET`。也可以先把 dump 下到 ECS 上，传本机路径。
- 目标库名必须以 `baoxiao_restore_` 开头且还不存在：脚本用元辉实例的超级用户（`docker exec yuanhui-postgres-1 psql -U yuanhui`，和 bootstrap 一样）建库（属主 `baoxiao`），再以 `baoxiao` 角色 `pg_restore --no-owner --no-acl`。`--files-to` 可选，不能是 `/data/baoxiao/files` 或和它互相包含。
- 完了打印各表行数、附件数，和 `status.json` 里记的对照（恢复的正是 status.json 记的那份时逐项比，对不上退出码 1；附件是增量的，OSS 上可以比那次多、不能少）。
- 演练完删掉：`docker exec yuanhui-postgres-1 psql -U yuanhui -d postgres -c 'DROP DATABASE baoxiao_restore_drill1'`、`rm -rf /root/bx-restore-drill1`。
- 真要换回在用的库：先停 app（`docker compose -p baoxiao … stop app`），核对恢复库无误后由把关人决定怎么切（改名或重新导入），不在脚本里做。

**测试**：`deploy/test/backup-restore.test.sh`（CI 的 image job 照 ECS 起 `yuanhui-postgres-1` 容器跑；本机没有 docker 时 `BX_TEST_PG=local`）：备份 → 恢复到新库 → 行数、附件、金额一致；增量、跳过 `tmp/`、失败计数、不重叠、各种拒绝、输出里没有口令。只在测试里用的开关 `BACKUP_TEST_OSS_DIR`（OSS 换成本机目录）、`BACKUP_TEST_PG=local`，`BX_DIR` 是 `/opt/baoxiao` 时脚本拒绝这些开关。

## 告警（备份和磁盘）

- `GET https://baoxiao.yuanhuishop.cn/healthz/backup`：不登录；上次备份成功在 30 小时内且磁盘剩余 > 10%（附件目录所在磁盘现量的、和 status.json 里备份时量的取小）时 200，否则 503，正文给原因（`还没有备份记录`、`上次成功的备份在 30 小时以前`、`磁盘剩余不到 10%`…），不带密钥、路径。只失败一次不算（30 小时到点自然会报）。和 `/healthz` 一样带应用的 CSP 等安全头和 `Cache-Control: no-store`。
- 本机已有的探测（元辉仓库 `deploy/probe/`，launchd 每 10 分钟）：把关人把这个地址加进 `PROBE_SITES`，**不是 200 连续 2 次就发 Bark**。不碰元辉服务器上的 outbox。
- 注意：探测的状态和告警按**主机名**分（`probe.ts` 的 `probeSite` 用 `site.host` 当键），同一个主机写两个地址会互相把失败次数清零、永远凑不够 2 次。所以 `baoxiao.yuanhuishop.cn` 只写 `https://baoxiao.yuanhuishop.cn/healthz/backup` 这一个：应用挂了是 502、备份或磁盘有问题是 503，都会报；证书检查照常。
- Caddy 不用改：`baoxiao.yuanhuishop.cn` 站点整站反代到应用，`/healthz`、`/healthz/backup` 由应用自己放行（其余接口要登录），安全头和缓存头都由应用给。
- 发布后的冒烟（`deploy/smoke.sh`）也看 `/healthz/backup`：通、是 JSON、有 CSP 和 no-store；还没备份过的 503 只提醒，不算失败。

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

`deploy/smoke.sh`：baoxiao 的 `/healthz`、`/healthz/backup`（通、是 JSON、有 CSP 和 no-store；503 只提醒）、首页、证书公开受信任、HTTP 308 到 HTTPS、HSTS、未知接口 404；元辉 `api.yuanhuishop.cn` 的 `/healthz`、`/v1/config` 照常。

## 看状态

- `ssh huang-shop 'cd /opt/baoxiao && docker compose -p baoxiao ps && docker stats --no-stream baoxiao-app-1 && cat current-tag && free -m'`
- 日志：`ssh huang-shop 'docker logs --tail 100 baoxiao-app-1'`
