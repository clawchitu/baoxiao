#!/usr/bin/env bash
# 在 ECS 上执行的发布步骤：deploy.sh 把它和 compose.yml 传到 /opt/baoxiao/incoming/ 后调用，不要在本机跑。
# 用法：bash /opt/baoxiao/incoming/remote-deploy.sh <40 位提交号> [--load <incoming/ 下的镜像 tar.gz>]
#   --load：先 docker load（image 工作流的 artifact），load 完删掉 tar；不带 --load 时镜像必须已在本机（回滚用）。
# 顺序：校验 → 载入镜像 → 备份当前 compose.yml / .env 到 prev/ → 换 APP_IMAGE → 迁移 → up -d → 探 /healthz。
#   迁移或启动、探活任何一步失败：换回 prev/ 的配置和上一个镜像再 up -d、再探一次；回滚也失败退出码 3。
# current-tag 只在整套成功后写。只动 baoxiao 自己的容器（compose 项目名 baoxiao），不碰元辉的任何东西。
# 退出码：0 成功；1 失败已回滚（或首次发布没有可回的）；2 参数或 .env 不对，什么都没动；3 回滚也失败，需人工。
set -euo pipefail
umask 077
TAG="${1:-}"; LOAD=""
shift || true
while [ $# -gt 0 ]; do
  case "$1" in
    --load) LOAD="${2:-}"; shift ;;
    *) echo "不认识的参数：$1" >&2; exit 2 ;;
  esac
  shift
done
[[ $TAG =~ ^[0-9a-f]{40}$ ]] || { echo "提交号要 40 位小写十六进制：$TAG" >&2; exit 2; }
IN=$(cd "$(dirname "$0")" && pwd)
D=$(dirname "$IN")
ENV="$D/.env"
[ -f "$ENV" ] || { echo "缺 $ENV（照 deploy/.env.example 填好）" >&2; exit 2; }
envval() { sed -n "s/^$1=//p" "$ENV" | tail -1; }
[[ $(envval DB_PASSWORD) =~ ^[A-Za-z0-9]{16,}$ ]] || { echo "DB_PASSWORD 只许字母数字、至少 16 位" >&2; exit 2; }
[[ $(envval SESSION_SECRET) =~ ^[A-Za-z0-9]{32,}$ ]] || { echo "SESSION_SECRET 只许字母数字、至少 32 位" >&2; exit 2; }
if [ -n "$LOAD" ]; then
  [[ $LOAD == "$IN"/* && $(basename "$LOAD") =~ ^baoxiao-image-[0-9a-f]{40}\.tar\.gz$ && -f $LOAD ]] \
    || { echo "--load 只收 $IN/ 下的 baoxiao-image-<提交号>.tar.gz：$LOAD" >&2; exit 2; }
fi
NEW="local/baoxiao/app:$TAG"
C=(docker compose -p baoxiao -f "$D/compose.yml" --project-directory "$D" --env-file "$ENV")

if [ -n "$LOAD" ]; then
  # 载入失败时什么都还没动：退出码 2（PR2 Opus 细节 1）
  gunzip -c "$LOAD" | docker load || { echo "docker load 失败" >&2; exit 2; }
  rm -f "$LOAD"
fi
docker image inspect "$NEW" > /dev/null || { echo "本机没有镜像 $NEW" >&2; exit 2; }
APP_IMAGE="$NEW" docker compose -p baoxiao -f "$IN/compose.yml" --project-directory "$D" --env-file "$ENV" config -q \
  || { echo "新 compose.yml 校验失败" >&2; exit 2; }

mkdir -p /data/baoxiao/files && chown 1000:1000 /data/baoxiao /data/baoxiao/files && chmod 700 /data/baoxiao/files
PREV=$(cat "$D/current-tag" 2>/dev/null || true)
echo "上一个版本：${PREV:-（无）} → 新版本：$TAG"
mkdir -p "$D/prev"
[ -f "$D/compose.yml" ] && cp -p "$D/compose.yml" "$D/prev/compose.yml"
cp -p "$ENV" "$D/prev/.env"

set_image() { { grep -v '^APP_IMAGE=' "$ENV" || true; echo "APP_IMAGE=$1"; } > "$ENV.tmp" && mv "$ENV.tmp" "$ENV"; }
healthy() {
  for _ in $(seq 1 30); do
    "${C[@]}" exec -T app python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=2).status == 200 else 1)" 2>/dev/null && return 0
    sleep 2
  done
  return 1
}
rollback() {
  echo "发布失败，回滚到 ${PREV:-（无）}" >&2
  if [ -z "$PREV" ]; then "${C[@]}" down || true; exit 1; fi
  [ -f "$D/prev/compose.yml" ] && cp -p "$D/prev/compose.yml" "$D/compose.yml"
  cp -p "$D/prev/.env" "$ENV"
  if "${C[@]}" up -d && healthy; then echo "已回滚到 $PREV" >&2; exit 1; fi
  echo "回滚也失败，需人工处理" >&2; exit 3
}

cp "$IN/compose.yml" "$D/compose.yml"
set_image "$NEW"
"${C[@]}" run --rm -T migrate || rollback
"${C[@]}" up -d || rollback
healthy || rollback
echo "$TAG" > "$D/current-tag"
chmod 644 "$D/current-tag"
# 旧镜像只留当前和最近 3 个（回滚用），不 prune，不碰别的项目的镜像
docker images local/baoxiao/app --format '{{.Tag}} {{.CreatedAt}}' | sort -k2 -r | awk 'NR>4 {print $1}' \
  | while read -r t; do [ "$t" != "$TAG" ] && [ "$t" != "$PREV" ] && docker rmi "local/baoxiao/app:$t" >/dev/null || true; done
echo "发布成功：$TAG"
