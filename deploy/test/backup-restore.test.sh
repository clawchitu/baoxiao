#!/usr/bin/env bash
# 备份 → 恢复到新库 → 行数、附件一致（PR-E 集成测试）。也测：只增不删的附件同步、跳过 tmp/、失败记进 status.json、
# 不重叠、restore.sh 的各种拒绝、口令不出现在输出里。两种跑法：
#   docker（CI 的 image job）：BX_TEST_APP_IMAGE=<刚打好的镜像> bash deploy/test/backup-restore.test.sh
#     照 ECS 起 postgres:16 容器（名字 yuanhui-postgres-1、yuanhui_db 网络上的别名 postgres、超级用户 yuanhui），
#     备份、恢复走和生产完全一样的 docker 路子；只有 OSS 换成本机目录（BACKUP_TEST_OSS_DIR）。迁移用这个镜像跑。
#   本机（没有 docker）：BX_TEST_PG=local bash deploy/test/backup-restore.test.sh
#     临时 initdb 一个 Postgres 16（PATH 里要有 initdb、pg_ctl、pg_dump、pg_restore、psql），跑完删掉；迁移用 server/ 的 uv。
# 退出码：0 全过；1 有失败。
set -euo pipefail
export LC_ALL=C
HERE=$(cd "$(dirname "$0")/.." && pwd)
REPO=$(cd "$HERE/.." && pwd)
MODE=${BX_TEST_PG:-docker}
T=$(mktemp -d "${TMPDIR:-/tmp}/bx-backup-test.XXXXXX")
D=$T/opt; DATA=$T/data; OSS=$T/oss
mkdir -p "$D" "$DATA/files" "$OSS"
PW=$(openssl rand -hex 12)            # baoxiao 角色（24 位字母数字）
ADMINPW=$(openssl rand -hex 12)
PASSPHRASE=$(openssl rand -hex 32)
pass=0; failed=0
ok() { pass=$((pass + 1)); echo "  ok  $*"; }
bad() { failed=$((failed + 1)); echo "  FAIL $*" >&2; }
check() { local name=$1; shift; if "$@"; then ok "$name"; else bad "$name"; fi; }

# flock：macOS 没有，本机跑法给一个只在这里用的替身（python fcntl 锁同一个打开的文件）
if ! command -v flock >/dev/null; then
  mkdir -p "$T/bin"
  cat > "$T/bin/flock" <<'PY'
#!/usr/bin/env python3
import fcntl, os, sys
fd = int(sys.argv[-1])
try:
    fcntl.flock(os.open(f"/dev/fd/{fd}", os.O_WRONLY), fcntl.LOCK_EX | fcntl.LOCK_NB)
except BlockingIOError:
    sys.exit(1)
PY
  chmod +x "$T/bin/flock"
  export PATH="$T/bin:$PATH"
fi

cleanup() {
  if [ "$MODE" = docker ]; then
    docker rm -f yuanhui-postgres-1 >/dev/null 2>&1 || true
  elif [ -n "${PGDATA_DIR:-}" ]; then
    pg_ctl -D "$PGDATA_DIR" -m immediate stop >/dev/null 2>&1 || true
  fi
  rm -rf "$T"
}
trap cleanup EXIT

{ echo "DB_PASSWORD=$PW"; echo "BACKUP_PASSPHRASE=$PASSPHRASE"; echo "BACKUP_OSS_ACCESS_KEY_ID="; echo "BACKUP_OSS_ACCESS_KEY_SECRET="; } > "$D/.env"
chmod 600 "$D/.env"
export BX_DIR=$D BX_DATA=$DATA BACKUP_TEST_OSS_DIR=$OSS

echo "── 起 Postgres（$MODE）"
if [ "$MODE" = docker ]; then
  : "${BX_TEST_APP_IMAGE:?docker 跑法要 BX_TEST_APP_IMAGE（迁移用）}"
  docker network inspect yuanhui_db >/dev/null 2>&1 || docker network create --internal yuanhui_db >/dev/null
  docker rm -f yuanhui-postgres-1 >/dev/null 2>&1 || true
  docker run -d --name yuanhui-postgres-1 --network yuanhui_db --network-alias postgres \
    -e POSTGRES_USER=yuanhui -e POSTGRES_PASSWORD="$ADMINPW" postgres:16 >/dev/null
  for _ in $(seq 1 60); do
    docker exec yuanhui-postgres-1 psql -h 127.0.0.1 -U yuanhui -d postgres -c 'select 1' >/dev/null 2>&1 && break
    sleep 1
  done
  DB=baoxiao
  admin() { docker exec -i yuanhui-postgres-1 psql -X -q -A -t -U yuanhui -v ON_ERROR_STOP=1 -d "$1"; }
  { echo "\\set pw '$PW'"; echo "SELECT format('CREATE ROLE baoxiao LOGIN PASSWORD %L', :'pw') \\gexec"; echo "CREATE DATABASE baoxiao OWNER baoxiao;"; } | admin postgres
  docker run --rm --network yuanhui_db -e DATABASE_URL="postgresql+psycopg://baoxiao:$PW@postgres:5432/baoxiao" "$BX_TEST_APP_IMAGE" python -m app.cli migrate
else
  export BACKUP_TEST_PG=local BACKUP_TEST_PGHOST=127.0.0.1 BACKUP_TEST_PGPORT=$((54000 + RANDOM % 900))
  export BACKUP_TEST_DB=baoxiao_backup_test BACKUP_TEST_PGADMIN=bxadmin BACKUP_TEST_PGADMIN_PASSWORD=$ADMINPW
  PGDATA_DIR=$T/pg
  printf '%s' "$ADMINPW" > "$T/adminpw"
  initdb -D "$PGDATA_DIR" -U bxadmin --auth=scram-sha-256 --pwfile="$T/adminpw" -E UTF8 --locale=C >/dev/null
  pg_ctl -D "$PGDATA_DIR" -o "-p $BACKUP_TEST_PGPORT -k $T -c listen_addresses=127.0.0.1" -l "$T/pg.log" -w start >/dev/null
  DB=$BACKUP_TEST_DB
  admin() { PGPASSWORD=$ADMINPW psql -X -q -A -t -h 127.0.0.1 -p "$BACKUP_TEST_PGPORT" -U bxadmin -v ON_ERROR_STOP=1 -d "$1"; }
  { echo "\\set pw '$PW'"; echo "SELECT format('CREATE ROLE baoxiao LOGIN PASSWORD %L', :'pw') \\gexec"; echo "CREATE DATABASE $DB OWNER baoxiao;"; } | admin postgres
  (cd "$REPO/server" && DATABASE_URL="postgresql+psycopg://baoxiao:$PW@127.0.0.1:$BACKUP_TEST_PGPORT/$DB" uv run -q python -m app.cli migrate)
fi

echo "── 造数据（全部虚构）"
U1=11111111-1111-4111-8111-111111111111; U2=22222222-2222-4222-8222-222222222222
TR=33333333-3333-4333-8333-333333333333; E1=44444444-4444-4444-8444-444444444444
E2=55555555-5555-4555-8555-555555555555; E3=66666666-6666-4666-8666-666666666666
A1=77777777-7777-4777-8777-777777777777; A2=88888888-8888-4888-8888-888888888888
K1="u/$U1/2026/11/$A1.jpg"; K2="u/$U1/2026/11/$A2.pdf"
admin "$DB" <<SQL
SET ROLE baoxiao;
INSERT INTO users (id, phone, name, status) VALUES ('$U1', '13800000001', '测试甲', 'active'), ('$U2', '13800000002', '测试乙', 'invited');
INSERT INTO trips (id, user_id, region, start_date, end_date) VALUES ('$TR', '$U1', '示例市', '2026-11-03', '2026-11-05');
INSERT INTO entries (id, user_id, mode, trip_id, date, amt_transport) VALUES ('$E1', '$U1', 'trip', '$TR', '2026-11-03', 128.50);
INSERT INTO entries (id, user_id, mode, trip_id, date, amt_lodging) VALUES ('$E2', '$U1', 'trip', '$TR', '2026-11-04', 360);
INSERT INTO entries (id, user_id, mode, client, date, amt_entertain) VALUES ('$E3', '$U1', 'local', '示例公司', '2026-11-10', 200);
INSERT INTO attachments (id, user_id, entry_id, kind, mime, size, sha256, storage_key) VALUES
  ('$A1', '$U1', '$E1', 'invoice', 'image/jpeg', 4, 'x', '$K1'), ('$A2', '$U1', '$E2', 'other', 'application/pdf', 4, 'y', '$K2');
SQL
mkdir -p "$DATA/files/u/$U1/2026/11" "$DATA/files/tmp"
printf 'JPG1' > "$DATA/files/$K1"; printf 'PDF2' > "$DATA/files/$K2"
printf 'half' > "$DATA/files/tmp/upload.part"         # 上传中的半截文件：不传
printf 'junk' > "$DATA/files/u/$U1/2026/11/notes.txt"  # 不是存储层的键：不传
src_counts() { admin "$DB" <<'SQL'
SELECT format('SELECT %L || ''|'' || count(*) FROM public.%I', tablename, tablename) FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename \gexec
SQL
}
SRC_COUNTS=$(src_counts)

echo "── 第一次备份"
out=$(bash "$HERE/backup.sh" 2>&1) && rc=0 || rc=$?
echo "$out" | sed 's/^/    /'
check "退出码 0" [ "$rc" = 0 ]
ST=$DATA/backup/status.json
check "status.json 写了、ok=true、连续失败 0" grep -q '"ok":true,"stage":"finish","consecutive_failures":0' "$ST"
check "status.json 权限 644" [ "$(stat -c %a "$ST" 2>/dev/null || stat -f %Lp "$ST")" = 644 ]
dump=$(cd "$OSS" && find db -name 'baoxiao-*.dump.enc' | head -1)
check "dump 上传到 db/YYYY/MM/baoxiao-YYYYMMDD-HHMMSS.dump.enc" grep -Eq '^db/[0-9]{4}/[0-9]{2}/baoxiao-[0-9]{8}-[0-9]{6}\.dump\.enc$' <<< "$dump"
check "status.json 记了这个 dump" grep -q "\"dump_key\":\"$dump\"" "$ST"
check "上传的是密文（不是 PGDMP 开头）" [ "$(head -c 5 "$OSS/$dump")" != PGDMP ]
if [ -f "$OSS/files/$K1" ] && [ -f "$OSS/files/$K2" ]; then ok "附件按相对路径传了 2 个"; else bad "附件按相对路径传了 2 个"; fi
if [ ! -e "$OSS/files/tmp" ] && [ ! -e "$OSS/files/u/$U1/2026/11/notes.txt" ]; then ok "tmp/ 和不认识的文件没传"; else bad "tmp/ 和不认识的文件没传"; fi
check "file_count=2、files_uploaded=2" grep -q '"file_count":2,"files_uploaded":2' "$ST"
check "行数记进 status.json（users 2、entries 3、attachments 2）" grep -q '"attachments":2,.*"entries":3,.*"users":2' "$ST"
check "输出里没有口令" bash -c '! grep -qF -e "$1" -e "$2" <<< "$3"' _ "$PW" "$PASSPHRASE" "$out"

echo "── 第二次备份：附件只传新的"
sleep 1
printf 'JPG3' > "$DATA/files/u/$U1/2026/11/99999999-9999-4999-8999-999999999999.jpg"
rm "$OSS/files/$K1"   # OSS 上删掉一个（模拟）：清单里有，不会重传——只增不删、不回头核对
bash "$HERE/backup.sh" > /dev/null 2>&1 && rc=0 || rc=$?
check "退出码 0" [ "$rc" = 0 ]
check "只传了 1 个新附件，共 3 个" grep -q '"file_count":3,"files_uploaded":1' "$ST"
check "两份 dump 都在（脚本不删）" [ "$(cd "$OSS" && find db -name '*.dump.enc' | wc -l | tr -d ' ')" = 2 ]
cp "$DATA/files/$K1" "$OSS/files/$K1"
dump=$(sed -n 's/.*"dump_key":"\([^"]*\)".*/\1/p' "$ST")
last_ok=$(sed -n 's/.*"last_success":\([0-9]*\).*/\1/p' "$ST")

echo "── 失败：口令不对"
cp "$D/.env" "$T/env.good"
sed -i.bak 's/^DB_PASSWORD=.*/DB_PASSWORD=wrongwrongwrong123456/' "$D/.env" && rm -f "$D/.env.bak"
out=$(bash "$HERE/backup.sh" 2>&1) && rc=0 || rc=$?
check "退出码 1" [ "$rc" = 1 ]
check "ok=false、连续失败 1、上次成功的时间和 dump 保留" \
  grep -q "\"last_success\":$last_ok,\"ok\":false,\"stage\":\"counts\",\"consecutive_failures\":1,.*\"dump_key\":\"$dump\"" "$ST"
check "失败输出里也没有口令" bash -c '! grep -qF -e "$1" -e wrongwrongwrong123456 <<< "$2"' _ "$PASSPHRASE" "$out"
bash "$HERE/backup.sh" > /dev/null 2>&1 || true
check "再失败一次：连续失败 2" grep -q '"consecutive_failures":2' "$ST"
cp "$T/env.good" "$D/.env"

echo "── 不重叠"
exec 8> "$D/backup-state/lock"
flock -n 8
bash "$HERE/backup.sh" > /dev/null 2>&1 && rc=0 || rc=$?
exec 8>&-
if [ "$rc" = 2 ] && grep -q '"consecutive_failures":2' "$ST"; then ok "已有一次在跑：退出码 2，不改 status.json"; else bad "已有一次在跑：退出码 2，不改 status.json"; fi

echo "── 恢复的拒绝"
R=$T/restored
for args in "--target-db baoxiao" "--target-db baoxiao_x" "--target-db baoxiao_restore_Bad" "--target-db baoxiao_restore_t1 --files-to $DATA/files" \
  "--target-db baoxiao_restore_t1 --files-to $DATA/files/u" "--target-db baoxiao_restore_t1 --files-to $DATA" "--target-db baoxiao_restore_t1 --nope"; do
  # shellcheck disable=SC2086
  bash "$HERE/restore.sh" "$dump" $args > /dev/null 2>&1 && rc=0 || rc=$?
  check "拒绝：$args" [ "$rc" = 2 ]
done
bash "$HERE/restore.sh" "db/2026/11/../../x.dump.enc" --target-db baoxiao_restore_t1 > /dev/null 2>&1 && rc=0 || rc=$?
check "拒绝：不对的 OSS 路径" [ "$rc" = 2 ]
check "在用的库一个字没动" [ "$(src_counts)" = "$SRC_COUNTS" ]

echo "── 先跑一次 backup，让 status.json 和要恢复的那份对上，再恢复（OSS 路径 + 附件）"
sleep 1
bash "$HERE/backup.sh" > /dev/null 2>&1
dump=$(sed -n 's/.*"dump_key":"\([^"]*\)".*/\1/p' "$ST")
out=$(bash "$HERE/restore.sh" "oss://baoxiao-backup/$dump" --target-db baoxiao_restore_t1 --files-to "$R" 2>&1) && rc=0 || rc=$?
echo "$out" | sed 's/^/    /'
check "退出码 0" [ "$rc" = 0 ]
check "说明对照的是同一份" grep -q "status.json 记的就是这一份备份" <<< "$out"
check "没有不一致" bash -c '! grep -q "不一致\|比备份时少" <<< "$1"' _ "$out"
restored=$(admin baoxiao_restore_t1 <<'SQL'
SELECT format('SELECT %L || ''|'' || count(*) FROM public.%I', tablename, tablename) FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename \gexec
SQL
)
check "恢复库每张表的行数和源库一样" [ "$restored" = "$SRC_COUNTS" ]
check "金额原样（Decimal）" [ "$(admin baoxiao_restore_t1 <<< "SELECT sum(amt_transport + amt_lodging + amt_entertain) FROM entries")" = 688.50 ]
if [ "$(cd "$R" && find . -type f | wc -l | tr -d ' ')" = 3 ] && cmp -s "$R/$K1" "$DATA/files/$K1"; then ok "附件恢复了 3 个、内容一样"; else bad "附件恢复了 3 个、内容一样"; fi
check "恢复库属主 baoxiao" [ "$(admin postgres <<< "SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = 'baoxiao_restore_t1'")" = baoxiao ]
check "输出里没有口令" bash -c '! grep -qF -e "$1" -e "$2" <<< "$3"' _ "$PW" "$PASSPHRASE" "$out"

echo "── 恢复：库已存在就拒绝；本机文件；口令不对"
bash "$HERE/restore.sh" "$OSS/$dump" --target-db baoxiao_restore_t1 > /dev/null 2>&1 && rc=0 || rc=$?
check "目标库已存在：退出码 2，不覆盖" [ "$rc" = 2 ]
out=$(bash "$HERE/restore.sh" "$OSS/$dump" --target-db baoxiao_restore_t2 2>&1) && rc=0 || rc=$?
if [ "$rc" = 0 ] && grep -q "记的就是这一份" <<< "$out"; then ok "本机文件恢复：退出码 0、对照同一份"; else bad "本机文件恢复：退出码 0、对照同一份"; fi
BACKUP_PASSPHRASE=$(openssl rand -hex 32) bash "$HERE/restore.sh" "$OSS/$dump" --target-db baoxiao_restore_t3 > /dev/null 2>&1 && rc=0 || rc=$?
if [ "$rc" = 1 ] && [ -z "$(admin postgres <<< "SELECT 1 FROM pg_database WHERE datname = 'baoxiao_restore_t3'")" ]; then ok "口令不对：退出码 1，不建库"; else bad "口令不对：退出码 1，不建库"; fi
check "在用的库还是原样" [ "$(src_counts)" = "$SRC_COUNTS" ]

echo "── OSS 的 AK 还没填：只留本机加密的 dump，14 天前的（只限自己的名字）删掉"
L=$DATA/backup/local
check "前面每次成功都在本机留了一份" [ "$(find "$L" -name 'baoxiao-*.dump.enc' | wc -l | tr -d ' ')" -ge 3 ]
touch -t 202601010000 "$L/baoxiao-20260101-031500.dump.enc" "$L/someone-else.dump.enc"
ndb=$(cd "$OSS" && find db -type f | wc -l | tr -d ' ')
sleep 1
out=$(env -u BACKUP_TEST_OSS_DIR bash "$HERE/backup.sh" 2>&1) && rc=0 || rc=$?
check "退出码 0" [ "$rc" = 0 ]
if grep -q '"ok":true,.*"oss":"disabled"' "$ST" && grep -q '"dump_key":"local/baoxiao-' "$ST"; then ok "status.json：ok、oss=disabled、dump 在本机"; else bad "status.json：ok、oss=disabled"; fi
check "没往 OSS 传" [ "$(cd "$OSS" && find db -type f | wc -l | tr -d ' ')" = "$ndb" ]
if [ ! -e "$L/baoxiao-20260101-031500.dump.enc" ] && [ -e "$L/someone-else.dump.enc" ]; then ok "只删了自己名字的旧文件"; else bad "本机留存清理"; fi
check "本机的 dump 是 600" [ "$(stat -c %a "$L"/baoxiao-2*.dump.enc 2>/dev/null | head -1 || stat -f %Lp "$(ls "$L"/baoxiao-2*.dump.enc | head -1)")" = 600 ]
latest=$(sed -n 's/.*"dump_key":"local\/\([^"]*\)".*/\1/p' "$ST")
out=$(bash "$HERE/restore.sh" "$L/$latest" --target-db baoxiao_restore_t4 2>&1) && rc=0 || rc=$?
if [ "$rc" = 0 ] && grep -q "记的就是这一份" <<< "$out"; then ok "本机留存的 dump 能恢复、对照同一份"; else bad "本机留存恢复"; echo "$out" >&2; fi

if [ "$MODE" = docker ]; then
  echo "── 首批账号的命令在 compose 的 migrate 服务里跑得通（deploy/README.md「首次部署」第 3 步，同一个 compose.yml）"
  docker network inspect yuanhui_edge >/dev/null 2>&1 || docker network create yuanhui_edge --subnet 172.30.0.0/24 >/dev/null
  printf 'DB_PASSWORD=%s\nSESSION_SECRET=%s\nAPP_IMAGE=%s\n' "$PW" "$(openssl rand -hex 32)" "$BX_TEST_APP_IMAGE" > "$T/compose.env"
  BX=(docker compose -p bxtest -f "$HERE/compose.yml" --env-file "$T/compose.env" --profile tools run --rm -T migrate python -m app.cli)
  out=$("${BX[@]}" create-admin --phone 13800000009 --name 测试管理员 2>&1) && rc=0 || rc=$?
  if [ "$rc" = 0 ] && grep -Eq '^https://baoxiao\.yuanhuishop\.cn/set-password#[A-Za-z0-9_-]{20,}$' <<< "$out"; then ok "create-admin 退出码 0、打印设置密码链接"; else bad "create-admin 退出码 0、打印设置密码链接"; fi
  out=$("${BX[@]}" reset-link --phone 13800000009 2>&1) && rc=0 || rc=$?
  if [ "$rc" = 0 ] && grep -q '/set-password#' <<< "$out"; then ok "reset-link 退出码 0、打印新链接"; else bad "reset-link 退出码 0、打印新链接"; fi
  out=$("${BX[@]}" list-users 2>&1) && rc=0 || rc=$?
  if [ "$rc" = 0 ] && grep -q "$(printf '测试管理员\t0009\t管理员\t待设密码')" <<< "$out" && ! grep -q 13800000009 <<< "$out"; then ok "list-users 只列尾号"; else bad "list-users 只列尾号"; fi
fi

echo
echo "通过 $pass 项，失败 $failed 项"
[ "$failed" = 0 ]
