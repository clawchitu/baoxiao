#!/usr/bin/env bash
# 每天备份一次（PR-E，plan.md PR12、Q4）：在 ECS 上由 baoxiao-backup.timer 每天 03:15（上海时间）触发，
# 也可以手动跑：systemctl start baoxiao-backup（或 bash /opt/baoxiao/backup.sh）。参照元辉的 backup.sh，但各跑各的：
# 不碰元辉的库、容器、文件和 outbox。
#   1. 数据库：和服务端同一个 postgres 镜像（docker inspect yuanhui-postgres-1 取，不拉新镜像）起临时容器，
#      只接 yuanhui_db 网络，以 baoxiao 角色 pg_dump -Fc baoxiao（只读这一个库）。口令经 PGPASSFILE（工作目录里 600 的文件）传，
#      不进命令行和日志。导出直接经管道交给 openssl 加密（AES-256-CBC + PBKDF2，口令 BACKUP_PASSPHRASE），明文不落盘；
#      加密后再解一遍、pg_restore --list 校验能读。
#   2. 上传：dump → oss://baoxiao-backup/db/YYYY/MM/baoxiao-YYYYMMDD-HHMMSS.dump.enc；
#      附件和存档 /data/baoxiao/files → oss://baoxiao-backup/files/<相对路径>，只增不删：本机记一份已传清单，
#      只传清单里没有的（存储里的文件存进去就不再改，见 server/app/storage）。不传 tmp/（上传中的半截文件）。
#      ossutil 2.x 官方静态二进制，校验 sha256 后放 /opt/baoxiao/bin/ossutil；AK 写进临时配置文件（600），不上命令行。
#   3. 每次（成功或失败）原子地写 /data/baoxiao/backup/status.json（644，app 容器只读挂载，GET /healthz/backup 读它）。
#   本机另留一份加密的 dump：/data/baoxiao/backup/local/baoxiao-YYYYMMDD-HHMMSS.dump.enc（root，600），留 14 天；
#      只删这个目录里符合这个名字的、14 天前的文件。OSS 的 AK 还没填（刚上线）时只做本机这份，跳过 OSS，status.json 记 "oss":"disabled"。
#   4. 脚本不删 OSS 上的任何东西：db/ 保留 60 天由 OSS 生命周期规则删（把关人配置，见 deploy/README.md「备份」）。
# 不重叠：flock，上一次还在跑就跳过（退出码 2，不改 status.json）。一次最多 15 分钟：service 的 TimeoutStartSec=900
#   到点发 SIGTERM，这里接住后记一次失败、删掉临时容器；附件上传到第 13 分钟还没传完就先停（已传的记进清单，下次接着传）。
# 退出码：0 成功；1 失败（status.json 记下失败的步骤）；2 已有一次在跑，跳过。
#
# 只在测试里用的开关（deploy/test/backup-restore.test.sh；BX_DIR 是 /opt/baoxiao 时一律拒绝）：
#   BACKUP_TEST_OSS_DIR=<目录>  不传 OSS，对象写到这个本机目录（键原样作相对路径）
#   BACKUP_TEST_PG=local        不用 docker，直接用本机 pg_dump / psql（连 BACKUP_TEST_PGHOST:BACKUP_TEST_PGPORT 的库 BACKUP_TEST_DB）
set -euo pipefail
umask 077
export LC_ALL=C

D=${BX_DIR:-/opt/baoxiao}
DATA=${BX_DATA:-/data/baoxiao}
ENV="$D/.env"
FILES="$DATA/files"
S="$DATA/backup"          # status.json：app 容器只读挂载
STATE="$D/backup-state"   # 锁、已传清单、上次成功的数字：只有 root 看得到
BUCKET=baoxiao-backup
ENDPOINT=oss-cn-shanghai-internal.aliyuncs.com
NET=yuanhui_db
PG_CONTAINER=yuanhui-postgres-1
DB=baoxiao
OSSUTIL_VERSION=2.4.1
STALE_STEP_SECONDS=780
LOCAL_KEEP_DAYS=14    # 上传附件最多花到第 13 分钟，留出写状态的时间

if [ -n "${BACKUP_TEST_OSS_DIR:-}${BACKUP_TEST_PG:-}" ]; then
  [ "$D" != /opt/baoxiao ] || { echo "BACKUP_TEST_* 只在测试里用，生产目录下拒绝" >&2; exit 2; }
  echo "测试模式：${BACKUP_TEST_OSS_DIR:+OSS 换成本机目录 }${BACKUP_TEST_PG:+本机 Postgres}" >&2
  [ "${BACKUP_TEST_PG:-}" = local ] && DB=${BACKUP_TEST_DB:?}
fi

mkdir -p "$STATE" "$S"
chmod 700 "$STATE"
chmod 755 "$DATA" "$S" 2>/dev/null || true
exec 9> "$STATE/lock"
if ! flock -n 9; then
  echo "上一次备份还在跑，这次跳过" >&2
  exit 2
fi

t0=$(date +%s)
stage=config
W=""
CNAME="baoxiao-backup-$$"
log() { echo "[$(date '+%F %T')] $*" >&2; }
cleanup() {
  if command -v docker >/dev/null 2>&1 && [ "${BACKUP_TEST_PG:-}" != local ]; then
    docker rm -f "$CNAME" "$CNAME-check" >/dev/null 2>&1 || true
  fi
  [ -n "$W" ] && rm -rf "$W"
  return 0
}
trap cleanup EXIT

# 上次成功的数字（失败时照抄进 status.json）
LAST_SUCCESS=0 DUMP_KEY="" DUMP_BYTES=0 FILE_COUNT=0 ROW_COUNTS="{}"
# shellcheck disable=SC1091
[ -f "$STATE/last-success.env" ] && . "$STATE/last-success.env"
FAILS=$(cat "$STATE/consecutive-failures" 2>/dev/null || echo 0)
[[ $FAILS =~ ^[0-9]+$ ]] || FAILS=0

disk_free_pct() { # 附件所在磁盘和 Docker 数据目录（Postgres 的数据在这）里剩得少的那个，整数百分比
  local dirs=("$DATA") root min=100 used
  if [ "${BACKUP_TEST_PG:-}" != local ] && root=$(docker info -f '{{.DockerRootDir}}' 2>/dev/null) && [ -d "$root" ]; then dirs+=("$root"); fi
  for d in "${dirs[@]}"; do
    used=$(df -P "$d" | awk 'NR == 2 { sub(/%/, "", $5); print $5 }')
    [[ $used =~ ^[0-9]+$ ]] && [ $((100 - used)) -lt "$min" ] && min=$((100 - used))
  done
  echo "$min"
}

write_status() { # write_status <ok true|false> <本次上传的附件数>
  local ok=$1 uploaded=$2 now disk
  now=$(date +%s)
  disk=$(disk_free_pct)
  printf '{"last_attempt":%s,"last_success":%s,"ok":%s,"stage":"%s","consecutive_failures":%s,"duration_s":%s,"dump_key":"%s","dump_bytes":%s,"file_count":%s,"files_uploaded":%s,"disk_free_pct":%s,"oss":"%s","row_counts":%s}\n' \
    "$now" "$LAST_SUCCESS" "$ok" "$stage" "$FAILS" $((now - t0)) "$DUMP_KEY" "$DUMP_BYTES" "$FILE_COUNT" "$uploaded" "$disk" "$OSS" "$ROW_COUNTS" \
    > "$S/status.json.tmp"
  chmod 644 "$S/status.json.tmp"
  mv "$S/status.json.tmp" "$S/status.json"
}

UPLOADED=0
OSS=enabled
fail() {
  FAILS=$((FAILS + 1))
  echo "$FAILS" > "$STATE/consecutive-failures"
  write_status false "$UPLOADED"
  log "备份失败：步骤 $stage（连续第 $FAILS 次）${1:+：$1}"
  if [ -n "$W" ]; then
    for f in "$W"/*.log; do [ -s "$f" ] && sed 's/^/  /' "$f" | tail -20 >&2; done
  fi
  exit 1
}
trap 'stage="$stage（被中断）"; fail' TERM INT

envval() { sed -n "s/^$1=//p" "$ENV" | tail -1; }
[ -f "$ENV" ] || fail "缺 $ENV"
DB_PASSWORD=$(envval DB_PASSWORD)
PASSPHRASE=$(envval BACKUP_PASSPHRASE)
AK_ID=$(envval BACKUP_OSS_ACCESS_KEY_ID)
AK_SECRET=$(envval BACKUP_OSS_ACCESS_KEY_SECRET)
[[ $DB_PASSWORD =~ ^[A-Za-z0-9]{16,}$ ]] || fail "DB_PASSWORD 不对"
[[ $PASSPHRASE =~ ^[A-Za-z0-9]{32,}$ ]] || fail "BACKUP_PASSPHRASE 要至少 32 位字母数字（bootstrap-ecs.sh 生成）"
if [ -n "${BACKUP_TEST_OSS_DIR:-}" ]; then
  :
elif [ -z "$AK_ID$AK_SECRET" ]; then
  OSS=disabled
  log "BACKUP_OSS_ACCESS_KEY_ID / _SECRET 还没填：只在本机留加密的 dump，不传 OSS"
else
  [[ $AK_ID =~ ^[A-Za-z0-9]{8,}$ && $AK_SECRET =~ ^[A-Za-z0-9]{8,}$ ]] || fail "BACKUP_OSS_ACCESS_KEY_ID / _SECRET 格式不对"
fi

W=$(mktemp -d "$STATE/work.XXXXXX")
# 口令都写成工作目录里的 600 文件，经文件传给 pg_dump / openssl / ossutil，不上命令行
printf 'postgres:5432:%s:baoxiao:%s\n' "$DB" "$DB_PASSWORD" > "$W/pgpass"
printf '%s' "$PASSPHRASE" > "$W/passphrase"
unset DB_PASSWORD PASSPHRASE

# ---- 跑 Postgres 客户端：生产在临时容器里（只接 yuanhui_db，和服务端同一个镜像），测试可以用本机的
if [ "${BACKUP_TEST_PG:-}" = local ]; then
  sed -i.bak "s/^postgres:5432:/${BACKUP_TEST_PGHOST:?}:${BACKUP_TEST_PGPORT:?}:/" "$W/pgpass" && rm -f "$W/pgpass.bak"
  pgc() { local name=$1; shift; PGPASSFILE="$W/pgpass" PGHOST=$BACKUP_TEST_PGHOST PGPORT=$BACKUP_TEST_PGPORT "$@"; : "$name"; }
else
  PG_IMAGE=${BACKUP_PG_IMAGE:-$(docker inspect -f '{{.Config.Image}}' "$PG_CONTAINER" 2>/dev/null || true)}
  [ -n "$PG_IMAGE" ] || fail "取不到 $PG_CONTAINER 的镜像"
  pgc() {
    local name=$1; shift
    docker run --rm -i --name "$name" --pull never --network "$NET" --memory 256m --security-opt no-new-privileges:true \
      --log-driver none -v "$W/pgpass:/run/pgpass:ro" -e PGPASSFILE=/run/pgpass -e PGHOST=postgres -e PGPORT=5432 \
      "$PG_IMAGE" "$@"
  }
fi

# ---- 上传：生产 ossutil，测试写本机目录
if [ "$OSS" = disabled ]; then
  :
elif [ -z "${BACKUP_TEST_OSS_DIR:-}" ]; then
  stage=ossutil
  OSSUTIL="$D/bin/ossutil"
  case "$(uname -m)" in
    x86_64) arch=amd64
      zip_sha=57ee4c56796a40144acd6b0b96b53b4ba75e5cec09c01d8d0313c09a5524022f
      bin_sha=bdbab73461e0e86ce8cdfe0984420b37077825f920a9aadf6e117f65016d70f1 ;;
    aarch64) arch=arm64
      zip_sha=be17e13f9e61ffeede0f0d3054bd0f4f146965f0f845bb8ec2ff88c5eb5638ed
      bin_sha=f533ae46764283eae5a6069abbba0af775ff2b39441d5211b3c84e99e40038ea ;;
    *) fail "不认识的架构 $(uname -m)" ;;
  esac
  sha() { sha256sum "$1" | awk '{print $1}'; }
  if [ ! -x "$OSSUTIL" ] || [ "$(sha "$OSSUTIL")" != "$bin_sha" ]; then
    log "安装 ossutil $OSSUTIL_VERSION（$arch）"
    name="ossutil-$OSSUTIL_VERSION-linux-$arch"
    curl -fsS --retry 3 --max-time 300 -o "$W/ossutil.zip" "https://gosspublic.alicdn.com/ossutil/v2/$OSSUTIL_VERSION/$name.zip" 2> "$W/ossutil.log" \
      || fail "下载 ossutil 失败"
    [ "$(sha "$W/ossutil.zip")" = "$zip_sha" ] || fail "ossutil 压缩包 sha256 不对"
    if command -v unzip >/dev/null; then
      unzip -p "$W/ossutil.zip" "$name/ossutil" > "$W/ossutil.bin"
    else
      python3 -I -c 'import sys, zipfile; sys.stdout.buffer.write(zipfile.ZipFile(sys.argv[1]).read(sys.argv[2]))' "$W/ossutil.zip" "$name/ossutil" > "$W/ossutil.bin"
    fi
    [ "$(sha "$W/ossutil.bin")" = "$bin_sha" ] || fail "ossutil 本体 sha256 不对"
    mkdir -p "$D/bin"
    install -m 755 "$W/ossutil.bin" "$OSSUTIL.tmp" && mv "$OSSUTIL.tmp" "$OSSUTIL"
  fi
  printf '[default]\naccessKeyID = %s\naccessKeySecret = %s\nregion = cn-shanghai\n' "$AK_ID" "$AK_SECRET" > "$W/oss.conf"
  put() { # put <本机文件> <对象键>
    (cd "$W" && env -i HOME="$W" PATH=/usr/bin:/bin "$OSSUTIL" cp "$1" "oss://$BUCKET/$2" -c "$W/oss.conf" -e "$ENDPOINT" \
      --ignore-env-var -f --no-progress --no-error-report --retry-times 3 --read-timeout 60 >> "$W/oss.log" 2>&1)
  }
else
  put() { mkdir -p "$(dirname "$BACKUP_TEST_OSS_DIR/$2")" && cp "$1" "$BACKUP_TEST_OSS_DIR/$2.tmp" && mv "$BACKUP_TEST_OSS_DIR/$2.tmp" "$BACKUP_TEST_OSS_DIR/$2"; }
fi
unset AK_ID AK_SECRET

# ---- 1. 各表行数（恢复后对照用）。在导出前一刻数：03:15 没人用，导出期间有人写的话可能差几行
stage=counts
pgc "$CNAME" psql -X -q -A -t -U baoxiao -d "$DB" -v ON_ERROR_STOP=1 > "$W/counts.txt" 2> "$W/counts.log" <<'SQL' || fail
SELECT format('SELECT %L || ''|'' || count(*) FROM public.%I', tablename, tablename)
  FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename \gexec
SQL
rows=""
while IFS='|' read -r t n; do
  [[ $t =~ ^[a-z_][a-z0-9_]*$ && $n =~ ^[0-9]+$ ]] || fail "行数结果不对：$t"
  rows+="${rows:+,}\"$t\":$n"
done < "$W/counts.txt"
[ -n "$rows" ] || fail "库里没有表"

# ---- 2. 导出 → 加密（明文不落盘）→ 解一遍校验
stage=dump
stamp=$(date +%Y%m%d-%H%M%S)
key="db/${stamp:0:4}/${stamp:4:2}/baoxiao-$stamp.dump.enc"
enc="$W/baoxiao-$stamp.dump.enc"
if ! (set -o pipefail
      pgc "$CNAME" pg_dump -U baoxiao -d "$DB" -Fc 2> "$W/dump.log" \
        | openssl enc -aes-256-cbc -pbkdf2 -iter 200000 -salt -pass "file:$W/passphrase" -out "$enc" 2> "$W/enc.log"); then
  fail
fi
[ -s "$enc" ] || fail "导出是空的"
stage=verify
if ! (set -o pipefail
      openssl enc -d -aes-256-cbc -pbkdf2 -iter 200000 -pass "file:$W/passphrase" -in "$enc" 2> "$W/dec.log" \
        | pgc "$CNAME-check" pg_restore --list > /dev/null 2> "$W/verify.log"); then
  fail "加密后的导出解不开或 pg_restore 读不了"
fi
bytes=$(wc -c < "$enc" | tr -d ' ')

# 本机留一份（加密的），只删自己建的、14 天前的
stage=local_copy
L="$S/local"
mkdir -p "$L" && chmod 700 "$L"
cp "$enc" "$L/${enc##*/}.tmp" && chmod 600 "$L/${enc##*/}.tmp" && mv "$L/${enc##*/}.tmp" "$L/${enc##*/}" || fail "本机留存失败"
find "$L" -maxdepth 1 -type f -name 'baoxiao-[0-9]*-[0-9]*.dump.enc' -mtime +$((LOCAL_KEEP_DAYS - 1)) -delete

if [ "$OSS" = enabled ]; then
stage=upload_db
put "$enc" "$key" || fail "上传数据库导出失败"
log "数据库已上传：$key（$bytes 字节）"
fi

# ---- 3. 附件和存档：只传清单里没有的
stage=upload_files
manifest="$STATE/uploaded-files.txt"
touch "$manifest"
# 只认存储层生成的键（server/app/storage KEY_RE），tmp/ 和别的东西不传
re='^u/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/[0-9]{4}/(0[1-9]|1[0-2])/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\.(jpg|png|webp|pdf|xlsx|docx|zip)$'
if [ -d "$FILES/u" ]; then
  (cd "$FILES" && find u -type f) | grep -E "$re" | sort > "$W/all.txt" || true
else
  : > "$W/all.txt"
fi
count=$(wc -l < "$W/all.txt" | tr -d ' ')
sort -u "$manifest" -o "$manifest"
if [ "$OSS" = enabled ]; then comm -23 "$W/all.txt" "$manifest" > "$W/new.txt"; else : > "$W/new.txt"; fi
while IFS= read -r rel; do
  [ $(($(date +%s) - t0)) -lt "$STALE_STEP_SECONDS" ] || fail "附件没传完就到时限了（已传 $UPLOADED 个，下次接着传）"
  put "$FILES/$rel" "files/$rel" || fail "上传附件失败（已传 $UPLOADED 个，下次接着传）"
  echo "$rel" >> "$manifest"
  UPLOADED=$((UPLOADED + 1))
done < "$W/new.txt"
log "附件共 $count 个，这次新传 $UPLOADED 个"

# ---- 4. 成功：记下这次的数字，写状态
stage=finish
[ "$OSS" = enabled ] || key="local/${enc##*/}"
LAST_SUCCESS=$(date +%s) DUMP_KEY=$key DUMP_BYTES=$bytes FILE_COUNT=$count ROW_COUNTS="{$rows}" FAILS=0
printf 'LAST_SUCCESS=%s\nDUMP_KEY=%s\nDUMP_BYTES=%s\nFILE_COUNT=%s\nROW_COUNTS=%q\n' \
  "$LAST_SUCCESS" "$DUMP_KEY" "$DUMP_BYTES" "$FILE_COUNT" "$ROW_COUNTS" > "$STATE/last-success.env.tmp"
mv "$STATE/last-success.env.tmp" "$STATE/last-success.env"
echo 0 > "$STATE/consecutive-failures"
write_status true "$UPLOADED"
log "备份成功，用时 $(( $(date +%s) - t0 )) 秒"
