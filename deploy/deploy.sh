#!/usr/bin/env bash
# 本机发布（plan.md PR2）：取 image 工作流打好的镜像 tar → 经 OSS 传输加速传到 ECS → 在 ECS 上跑 remote-deploy.sh → 冒烟。
# 用法：deploy/deploy.sh <40 位提交号> [--execute] [--allow-branch]
#   默认 dry-run，只打印要做的事。默认只发 main 上的提交（git merge-base --is-ancestor <提交> origin/main）；
#   合并前在 ECS 上验证分支，加 --allow-branch（分支的镜像先 gh workflow run image.yml --ref <分支> 打出来）。
#   回滚：用上一个提交号再跑一次（ECS 上留着最近几个镜像，本机也可以重新下 artifact，artifact 保留 7 天）。
# 跨境直传 ECS 只有几十 KB/s，所以走 OSS：开传输加速 → 从本机经加速域名上传到 oss://baoxiao-backup/tmp/
#   → 生成 10 分钟有效、走内网域名的签名链接 → ECS 用 curl 内网下载 → 删对象、关传输加速（失败也关，trap）。
# 阿里云密钥从本机钥匙串取（黄总账号 RAM 用户 chitu），只在本机命令里用，不传到 ECS、不打印。
set -euo pipefail
SHA="${1:-}"; EXEC=0; ALLOW_BRANCH=0
shift || true
for a in "$@"; do
  case "$a" in
    --execute) EXEC=1 ;;
    --allow-branch) ALLOW_BRANCH=1 ;;
    *) echo "不认识的参数：$a" >&2; exit 2 ;;
  esac
done
[[ $SHA =~ ^[0-9a-f]{40}$ ]] || { echo "用法：$0 <40 位提交号> [--execute] [--allow-branch]" >&2; exit 2; }
HERE=$(cd "$(dirname "$0")" && pwd)
if [ "$ALLOW_BRANCH" = 0 ]; then
  git -C "$HERE/.." fetch -q origin main
  git -C "$HERE/.." merge-base --is-ancestor "$SHA" origin/main || { echo "$SHA 不在 origin/main 上；验证分支要加 --allow-branch" >&2; exit 2; }
fi
REPO=clawchitu/baoxiao
ECS="${ECS_HOST:-huang-shop}"
BUCKET="${BX_OSS_BUCKET:-baoxiao-backup}"
NAME="baoxiao-image-$SHA.tar.gz"

run_id=$(gh run list -R "$REPO" --workflow image.yml --commit "$SHA" --status success --json databaseId,event \
  -q '[.[] | select(.event == "push" or .event == "workflow_dispatch")][0].databaseId // empty')
[ -n "$run_id" ] || { echo "提交 $SHA 上没有成功的 image 运行（main 上 push 或手动触发的才有 tar）" >&2; exit 2; }
echo "镜像：image 运行 $run_id，$NAME"
if [ "$EXEC" = 0 ]; then
  echo "dry-run：会下载 artifact、经 OSS 传到 $ECS:/opt/baoxiao/incoming/、跑 remote-deploy.sh $SHA --load、冒烟。加 --execute 执行。"
  exit 0
fi

# 密钥不上命令行（PR2 Codex 必须修 1）：写进临时目录（mktemp -d，700）里的 ossutil 配置文件（600），
# 直接调 ossutil 本体（不经 aliyun 包装：包装会带上默认 profile 的地域和账号），HOME 指向临时目录，读不到别的配置。
OSSUTIL="${OSSUTIL:-$(command -v ossutil || echo "$HOME/.aliyun/ossutil")}"
[ -x "$OSSUTIL" ] || { echo "找不到 ossutil（aliyun ossutil 装一次就有 ~/.aliyun/ossutil）" >&2; exit 2; }
# 先取到变量里并检查非空：取不到就停，不写空密钥（否则后面关传输加速也会失败，误报「没关掉」）
AK_ID=$(security find-generic-password -s tomo-credential-broker -a aliyun-huang-ak-id -w 2>/dev/null || true)
AK_SECRET=$(security find-generic-password -s tomo-credential-broker -a aliyun-huang-ak-secret -w 2>/dev/null || true)
[ -n "$AK_ID" ] && [ -n "$AK_SECRET" ] || { echo "钥匙串里取不到阿里云密钥（tomo-credential-broker / aliyun-huang-ak-id、aliyun-huang-ak-secret）" >&2; exit 2; }
WORK=$(mktemp -d)
( umask 077
  printf '[default]\naccessKeyID = %s\naccessKeySecret = %s\nregion = cn-shanghai\n' \
    "$AK_ID" "$AK_SECRET" > "$WORK/ossutil.conf" )
unset AK_ID AK_SECRET
oss() { env -i HOME="$WORK" PATH=/usr/bin:/bin "$OSSUTIL" -c "$WORK/ossutil.conf" "$@"; }
accel_on=0
cleanup() {
  if [ "$accel_on" = 1 ]; then
    oss rm -f "oss://$BUCKET/tmp/$NAME" >/dev/null 2>&1 || echo "警告：OSS 上的 tmp/$NAME 没删掉（生命周期 1 天后会删）" >&2
    oss api put-bucket-transfer-acceleration --bucket "$BUCKET" --transfer-acceleration-configuration '{"Enabled": false}' >/dev/null \
      || echo "警告：传输加速没关掉，手动关：ossutil api put-bucket-transfer-acceleration --bucket $BUCKET …" >&2
  fi
  rm -rf "$WORK"
}
trap cleanup EXIT

gh run download "$run_id" -R "$REPO" -n "baoxiao-image-$SHA" -D "$WORK"
(cd "$WORK" && sha256sum -c "$NAME.sha256" 2>/dev/null || shasum -a 256 -c "$NAME.sha256")

# 先置标记再开：开加速的命令在服务端生效、客户端却报错时，trap 也会去关（关一次已经关着的没有副作用）
accel_on=1
oss api put-bucket-transfer-acceleration --bucket "$BUCKET" --transfer-acceleration-configuration '{"Enabled": true}' >/dev/null
# 刚开加速域名可能要几十秒才生效，上传失败就等一会儿重试
for i in 1 2 3 4 5 6; do
  if oss cp -f "$WORK/$NAME" "oss://$BUCKET/tmp/$NAME" -e oss-accelerate.aliyuncs.com >/dev/null; then break; fi
  [ "$i" = 6 ] && { echo "上传 OSS 失败" >&2; exit 1; }
  sleep 20
done
url=$(oss presign "oss://$BUCKET/tmp/$NAME" --expires-duration 10m -e oss-cn-shanghai-internal.aliyuncs.com | grep -E '^https?://' | head -1)
[ -n "$url" ] || { echo "生成签名链接失败" >&2; exit 1; }

ssh "$ECS" 'mkdir -p /opt/baoxiao/incoming && chmod 700 /opt/baoxiao'
# 签名链接经 stdin 交给 curl 的配置（-K -），不上 ECS 的命令行和 shell 历史（PR2 Codex 必须修 1 同类位置）
printf 'url = "%s"\n' "$url" | ssh "$ECS" "curl -fsS --retry 3 -K - -o /opt/baoxiao/incoming/$NAME"
(cd "$WORK" && cat "$NAME.sha256") | ssh "$ECS" "cd /opt/baoxiao/incoming && sha256sum -c -"
for f in compose.yml remote-deploy.sh backup.sh restore.sh baoxiao-backup.service baoxiao-backup.timer; do
  ssh "$ECS" "cat > /opt/baoxiao/incoming/$f" < "$HERE/$f"
done
ssh "$ECS" "bash /opt/baoxiao/incoming/remote-deploy.sh $SHA --load /opt/baoxiao/incoming/$NAME"
# 冒烟失败不自动回滚（新版本已经在跑、ECS 内部探活已过，多半是 Caddy、证书或网络的问题）：打印回滚办法，退出码 4
if ! "$HERE/smoke.sh"; then
  echo "发布成功但冒烟没过。先看 deploy/README.md「冒烟」；要回滚：deploy/deploy.sh <上一个提交号> --execute（ECS 上 docker images local/baoxiao/app 看有哪些）" >&2
  exit 4
fi
