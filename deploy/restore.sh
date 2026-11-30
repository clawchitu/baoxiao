#!/usr/bin/env bash
# 从备份恢复到一个新库（PR-E）：恢复演练、或者出事以后先恢复出来核对。绝不碰在用的库 baoxiao 和 /data/baoxiao/files。
# 用法（ECS 上，root）：
#   bash /opt/baoxiao/restore.sh <dump> --target-db baoxiao_restore_<后缀> [--files-to <目录>]
#   <dump>：OSS 上的路径（oss://baoxiao-backup/db/2026/12/baoxiao-20261201-031500.dump.enc 或 db/2026/12/…），
#           或者本机的 .dump.enc 文件。
#   --target-db：必须以 baoxiao_restore_ 开头、还不存在；脚本建这个库（属主 baoxiao）再 pg_restore 进去。已存在就拒绝，不覆盖。
#   --files-to：可选，把 OSS 上的附件 files/ 下载到这个目录（不能是 /data/baoxiao/files，也不能在它里面或包含它；要空目录或不存在）。
# 读 OSS 要有读权限的 AK：备份用的那把只能写，所以从环境变量 RESTORE_OSS_ACCESS_KEY_ID / RESTORE_OSS_ACCESS_KEY_SECRET 取，
#   没设就在终端里提示输入（不回显）。只写进临时配置文件（600），用完删掉。
# 解密口令：/opt/baoxiao/.env 的 BACKUP_PASSPHRASE；在别的机器上恢复时设环境变量 BACKUP_PASSPHRASE 或按提示输入。
# 解密的明文直接经管道交给 pg_restore，不落盘。
# 建库用元辉 Postgres 实例的超级用户（docker exec yuanhui-postgres-1 psql -U yuanhui，和 bootstrap-ecs.sh 一样），只执行
#   CREATE DATABASE baoxiao_restore_… OWNER baoxiao；恢复本身用 baoxiao 角色在临时容器里跑 pg_restore --no-owner --no-acl。
# 完了打印各表行数、附件文件数，和 /data/baoxiao/backup/status.json 里记的（那一次备份时的）对照。
# 演练完删掉恢复库：docker exec yuanhui-postgres-1 psql -U yuanhui -d postgres -c 'DROP DATABASE baoxiao_restore_…'
# 退出码：0 恢复完、行数（是 status.json 记的那一份时）对得上；1 失败或对不上；2 参数不对，什么都没动。
#
# 只在测试里用的开关同 backup.sh（BACKUP_TEST_OSS_DIR、BACKUP_TEST_PG=local；BX_DIR 是 /opt/baoxiao 时拒绝），
# 另外 BACKUP_TEST_PG=local 时建库用 BACKUP_TEST_PGADMIN（本机超级用户，口令 BACKUP_TEST_PGADMIN_PASSWORD）。
set -euo pipefail
umask 077
export LC_ALL=C

D=${BX_DIR:-/opt/baoxiao}
DATA=${BX_DATA:-/data/baoxiao}
ENV="$D/.env"
LIVE_FILES="$DATA/files"
STATUS="$DATA/backup/status.json"
BUCKET=baoxiao-backup
ENDPOINT=oss-cn-shanghai-internal.aliyuncs.com
NET=yuanhui_db
PG_CONTAINER=yuanhui-postgres-1

usage() { echo "用法：$0 <dump 的 OSS 路径或本机文件> --target-db baoxiao_restore_<后缀> [--files-to <目录>]" >&2; exit 2; }
SRC="${1:-}"; TARGET=""; FILES_TO=""
[ -n "$SRC" ] || usage
shift
while [ $# -gt 0 ]; do
  case "$1" in
    --target-db) TARGET="${2:-}"; shift ;;
    --files-to) FILES_TO="${2:-}"; shift ;;
    *) echo "不认识的参数：$1" >&2; usage ;;
  esac
  shift
done
[[ $TARGET =~ ^baoxiao_restore_[a-z0-9_]{1,40}$ ]] || { echo "--target-db 必须是 baoxiao_restore_ 开头（小写字母、数字、下划线）：${TARGET:-（没给）}" >&2; exit 2; }
if [ -n "${BACKUP_TEST_OSS_DIR:-}${BACKUP_TEST_PG:-}" ]; then
  [ "$D" != /opt/baoxiao ] || { echo "BACKUP_TEST_* 只在测试里用，生产目录下拒绝" >&2; exit 2; }
fi

# 附件目录：不能是在用的目录，也不能和它互相包含
if [ -n "$FILES_TO" ]; then
  mkdir -p "$FILES_TO"
  to=$(cd "$FILES_TO" && pwd -P)
  live=$(cd "$LIVE_FILES" 2>/dev/null && pwd -P || echo "$LIVE_FILES")
  case "$to/" in "$live/"*) echo "--files-to 不能是 $LIVE_FILES 或它里面的目录" >&2; exit 2 ;; esac
  case "$live/" in "$to/"*) echo "--files-to 不能包含 $LIVE_FILES" >&2; exit 2 ;; esac
  [ -z "$(ls -A "$to")" ] || { echo "--files-to 要是空目录：$to" >&2; exit 2; }
fi

# dump 从哪来
KEY=""; LOCAL=""
case "$SRC" in
  oss://"$BUCKET"/db/*) KEY=${SRC#oss://"$BUCKET"/} ;;
  db/*) KEY=$SRC ;;
  *) LOCAL=$SRC ;;
esac
if [ -n "$KEY" ]; then
  [[ $KEY =~ ^db/[0-9]{4}/[0-9]{2}/baoxiao-[0-9]{8}-[0-9]{6}\.dump\.enc$ ]] || { echo "OSS 路径不对：$SRC" >&2; exit 2; }
else
  [ -f "$LOCAL" ] || { echo "找不到文件：$LOCAL" >&2; exit 2; }
fi

W=$(mktemp -d "${TMPDIR:-/tmp}/bx-restore.XXXXXX")
trap 'rm -rf "$W"' EXIT
step() { echo "── $*" >&2; }

envval() { [ -f "$ENV" ] && sed -n "s/^$1=//p" "$ENV" | tail -1; }
ask() { # ask <提示>：从终端读一行，不回显
  local v
  [ -r /dev/tty ] || { echo "要输入 $1，但没有终端" >&2; exit 2; }
  read -rs -p "$1：" v < /dev/tty; echo >&2
  printf '%s' "$v"
}
pass=${BACKUP_PASSPHRASE:-$(envval BACKUP_PASSPHRASE || true)}
[ -n "$pass" ] || pass=$(ask "备份解密口令 BACKUP_PASSPHRASE")
printf '%s' "$pass" > "$W/passphrase"
unset pass BACKUP_PASSPHRASE
dbpw=$(envval DB_PASSWORD || true)
[ -n "$dbpw" ] || dbpw=$(ask "baoxiao 角色的数据库口令")

# ---- Postgres：生产在临时容器里以 baoxiao 角色连（只接 yuanhui_db），建库用超级用户
if [ "${BACKUP_TEST_PG:-}" = local ]; then
  printf '%s:%s:*:baoxiao:%s\n' "${BACKUP_TEST_PGHOST:?}" "${BACKUP_TEST_PGPORT:?}" "$dbpw" > "$W/pgpass"
  pgc() { PGPASSFILE="$W/pgpass" PGHOST=$BACKUP_TEST_PGHOST PGPORT=$BACKUP_TEST_PGPORT "$@"; }
  admin_psql() { PGPASSWORD=${BACKUP_TEST_PGADMIN_PASSWORD:-} psql -X -q -h "$BACKUP_TEST_PGHOST" -p "$BACKUP_TEST_PGPORT" -U "${BACKUP_TEST_PGADMIN:?}" -d postgres -v ON_ERROR_STOP=1 "$@"; }
else
  printf 'postgres:5432:*:baoxiao:%s\n' "$dbpw" > "$W/pgpass"
  PG_IMAGE=${BACKUP_PG_IMAGE:-$(docker inspect -f '{{.Config.Image}}' "$PG_CONTAINER")}
  pgc() {
    docker run --rm -i --pull never --network "$NET" --memory 256m --security-opt no-new-privileges:true --log-driver none \
      -v "$W/pgpass:/run/pgpass:ro" -e PGPASSFILE=/run/pgpass -e PGHOST=postgres -e PGPORT=5432 "$PG_IMAGE" "$@"
  }
  admin_psql() { docker exec -i "$PG_CONTAINER" psql -X -q -U yuanhui -d postgres -v ON_ERROR_STOP=1 "$@"; }
fi
unset dbpw

# ---- OSS：读权限的 AK（不是备份那把）
if [ -n "$KEY" ] || [ -n "$FILES_TO" ]; then
  if [ -z "${BACKUP_TEST_OSS_DIR:-}" ]; then
    OSSUTIL="$D/bin/ossutil"
    [ -x "$OSSUTIL" ] || { echo "没有 $OSSUTIL（先跑一次 backup.sh 会装上）" >&2; exit 2; }
    id=${RESTORE_OSS_ACCESS_KEY_ID:-}; [ -n "$id" ] || id=$(ask "能读 baoxiao-backup 的 AccessKey ID")
    sec=${RESTORE_OSS_ACCESS_KEY_SECRET:-}; [ -n "$sec" ] || sec=$(ask "AccessKey Secret")
    printf '[default]\naccessKeyID = %s\naccessKeySecret = %s\nregion = cn-shanghai\n' "$id" "$sec" > "$W/oss.conf"
    unset id sec RESTORE_OSS_ACCESS_KEY_ID RESTORE_OSS_ACCESS_KEY_SECRET
    oss() { (cd "$W" && env -i HOME="$W" PATH=/usr/bin:/bin "$OSSUTIL" "$@" -c "$W/oss.conf" -e "$ENDPOINT" --ignore-env-var --no-progress); }
    get() { oss cp "oss://$BUCKET/$1" "$2" -f; }
    get_files() { oss cp -r "oss://$BUCKET/files/" "$1/" -f; }
  else
    get() { cp "$BACKUP_TEST_OSS_DIR/$1" "$2"; }
    get_files() { if [ -d "$BACKUP_TEST_OSS_DIR/files" ]; then cp -R "$BACKUP_TEST_OSS_DIR/files/." "$1/"; fi; }
  fi
fi

if [ -n "$KEY" ]; then
  step "1. 下载 $KEY"
  get "$KEY" "$W/dump.enc"
  ENC="$W/dump.enc"
else
  step "1. 用本机文件 $LOCAL"
  ENC=$LOCAL
fi
decrypt() { openssl enc -d -aes-256-cbc -pbkdf2 -iter 200000 -pass "file:$W/passphrase" -in "$ENC"; }

step "2. 解密并校验（pg_restore --list）"
(set -o pipefail; decrypt | pgc pg_restore --list > /dev/null) || { echo "解不开（口令不对？）或不是 pg_dump 的导出" >&2; exit 1; }

step "3. 建新库 $TARGET（已存在就停）"
exists=$(admin_psql -A -t -c "SELECT 1 FROM pg_database WHERE datname = '$TARGET'")
[ -z "$exists" ] || { echo "库 $TARGET 已经存在，不覆盖；换一个名字，或者先删掉它" >&2; exit 2; }
admin_psql -c "CREATE DATABASE $TARGET OWNER baoxiao ENCODING 'UTF8' TEMPLATE template0"

step "4. pg_restore 到 $TARGET"
(set -o pipefail; decrypt | pgc pg_restore -U baoxiao -d "$TARGET" --no-owner --no-acl --exit-on-error) \
  || { echo "pg_restore 失败；$TARGET 里可能是半截数据，查完删掉它" >&2; exit 1; }

file_count=""
if [ -n "$FILES_TO" ]; then
  step "5. 下载附件到 $FILES_TO"
  get_files "$FILES_TO"
  file_count=$(cd "$FILES_TO" && find . -type f | wc -l | tr -d ' ')
fi

step "核对"
pgc psql -X -q -A -t -U baoxiao -d "$TARGET" -v ON_ERROR_STOP=1 > "$W/counts.txt" <<'SQL'
SELECT format('SELECT %L || ''|'' || count(*) FROM public.%I', tablename, tablename)
  FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename \gexec
SQL
st=""; st_key=""
if [ -r "$STATUS" ]; then
  st=$(grep -o '"row_counts":{[^}]*}' "$STATUS" | sed 's/^"row_counts":{//; s/}$//' | tr ',' '\n' | tr -d '"' || true)
  st_key=$(sed -n 's/.*"dump_key":"\([^"]*\)".*/\1/p' "$STATUS")
  st_files=$(sed -n 's/.*"file_count":\([0-9]*\).*/\1/p' "$STATUS")
fi
same_dump=0
if [ -n "$st_key" ] && { [ "$KEY" = "$st_key" ] || [ "$(basename "$SRC")" = "$(basename "$st_key")" ]; }; then same_dump=1; fi
if [ "$same_dump" = 1 ]; then
  echo "status.json 记的就是这一份备份（$st_key），逐项对照："
else
  echo "status.json 记的是另一份备份（${st_key:-没有记录}），下面的对照只供参考："
fi
bad=0
printf '%-24s %10s %10s\n' 表 恢复后 备份时
while IFS='|' read -r t n; do
  b=$(printf '%s\n' "$st" | sed -n "s/^$t:\([0-9]*\)$/\1/p")
  mark=""
  if [ "$same_dump" = 1 ] && [ "$b" != "$n" ]; then mark="  ← 不一致"; bad=1; fi
  printf '%-24s %10s %10s%s\n' "$t" "$n" "${b:--}" "$mark"
done < "$W/counts.txt"
if [ -n "$file_count" ]; then
  mark=""
  # 附件是增量同步的：OSS 上的可以比那次备份时多（之后又传的），不能少
  if [ "$same_dump" = 1 ] && [ -n "${st_files:-}" ] && [ "$file_count" -lt "$st_files" ]; then mark="  ← 比备份时少"; bad=1; fi
  printf '%-24s %10s %10s%s\n' 附件文件数 "$file_count" "${st_files:--}" "$mark"
fi
if [ "$bad" = 1 ]; then echo "恢复完，但和备份时的数对不上" >&2; exit 1; fi
echo "恢复完：库 $TARGET${FILES_TO:+，附件在 $FILES_TO}。核对完删掉：DROP DATABASE $TARGET"
