#!/usr/bin/env bash
# 首次部署前在 ECS 上跑一次（幂等，可重跑）：建目录和 .env、在元辉的 Postgres 实例里建自己的库和角色。
# 用法（本机）：ssh huang-shop 'bash -s' < deploy/bootstrap-ecs.sh
# 只做这几件事，不动元辉的容器、配置和数据：
#   1. /opt/baoxiao（700）、/opt/baoxiao/.env（600，口令在 ECS 上生成，不经过本机；PR-E 起补上 BACKUP_PASSPHRASE）、
#      /data/baoxiao/files（属主 1000）、/data/baoxiao/backup（root，755，备份状态）
#   2. 角色 baoxiao（LOGIN，非超级用户，不能建库建角色）、库 baoxiao（属主 baoxiao）
#   3. 收回 PUBLIC 对 yuanhui、baoxiao 两个库的 CONNECT：baoxiao 角色连不了元辉的库；
#      元辉只用超级用户 yuanhui 连（已核对实例里只有这一个登录角色），不受影响。再给 baoxiao 角色 CONNECT baoxiao。
set -euo pipefail
umask 077
D=/opt/baoxiao
mkdir -p "$D/incoming" "$D/prev" && chmod 700 "$D"
if [ ! -f "$D/.env" ]; then
  { echo "DB_PASSWORD=$(openssl rand -hex 24)"; echo "SESSION_SECRET=$(openssl rand -hex 32)"; echo "AMAP_KEY="; } > "$D/.env"
  echo "已生成 $D/.env"
fi
chmod 600 "$D/.env"
# 备份（PR-E）：加密口令在 ECS 上生成，不经过本机（另存一份见 deploy/README.md「备份」）；OSS 的 AK 留空，由把关人填
if ! grep -q '^BACKUP_PASSPHRASE=.' "$D/.env"; then
  { grep -v '^BACKUP_PASSPHRASE=' "$D/.env" || true; echo "BACKUP_PASSPHRASE=$(openssl rand -hex 32)"; } > "$D/.env.tmp"
  chmod 600 "$D/.env.tmp" && mv "$D/.env.tmp" "$D/.env"
  echo "已生成 BACKUP_PASSPHRASE：马上另存一份（ECS 没了它也没了，备份就解不开）"
fi
for k in BACKUP_OSS_ACCESS_KEY_ID BACKUP_OSS_ACCESS_KEY_SECRET; do grep -q "^$k=" "$D/.env" || echo "$k=" >> "$D/.env"; done
mkdir -p /data/baoxiao/files && chown 1000:1000 /data/baoxiao /data/baoxiao/files && chmod 700 /data/baoxiao/files
mkdir -p /data/baoxiao/backup && chown 0:0 /data/baoxiao/backup && chmod 755 /data/baoxiao/backup
pw=$(sed -n 's/^DB_PASSWORD=//p' "$D/.env")
[[ $pw =~ ^[A-Za-z0-9]{16,}$ ]] || { echo "DB_PASSWORD 不对" >&2; exit 2; }
PG=(docker exec -i yuanhui-postgres-1 psql -U yuanhui -d postgres -v ON_ERROR_STOP=1 -q)
# 口令经 stdin 传给 psql（psql 变量），不出现在命令行
{
  echo "\\set pw '$pw'"
  cat <<'SQL'
SELECT format('CREATE ROLE baoxiao LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT CONNECTION LIMIT 10 PASSWORD %L', :'pw')
  WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'baoxiao') \gexec
SELECT format('ALTER ROLE baoxiao PASSWORD %L', :'pw') \gexec
SELECT 'CREATE DATABASE baoxiao OWNER baoxiao ENCODING ''UTF8'' TEMPLATE template0'
  WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'baoxiao') \gexec
REVOKE CONNECT, TEMPORARY ON DATABASE yuanhui FROM PUBLIC;
REVOKE CONNECT, TEMPORARY ON DATABASE baoxiao FROM PUBLIC;
REVOKE CONNECT, TEMPORARY ON DATABASE postgres FROM PUBLIC;
GRANT CONNECT, TEMPORARY ON DATABASE baoxiao TO baoxiao;
SQL
} | "${PG[@]}"
# 库里的 public schema 只给 baoxiao 用
docker exec -i yuanhui-postgres-1 psql -U yuanhui -d baoxiao -v ON_ERROR_STOP=1 -q <<'SQL'
REVOKE ALL ON SCHEMA public FROM PUBLIC;
ALTER SCHEMA public OWNER TO baoxiao;
SQL
echo "bootstrap 完成"
