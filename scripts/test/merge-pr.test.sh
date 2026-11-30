#!/usr/bin/env bash
# scripts/merge-pr.sh 的离线测试（用假 gh，不连 GitHub）。用法：bash scripts/test/merge-pr.test.sh
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
SCRIPT="$HERE/../merge-pr.sh"
BIN=$(mktemp -d); cp "$HERE/fake-gh" "$BIN/gh"
SHA=bbbbbbb1111222233334444555566667777aaaa
pass=0; failn=0

setup() { # setup <comments json 数组> [<server-ci 结论>] [<e2e 结论，none = 没有运行>]
  FIXTURE=$(mktemp -d); export FIXTURE
  echo "{\"state\":\"open\",\"draft\":false,\"base\":{\"ref\":\"main\"},\"head\":{\"sha\":\"$SHA\"},\"mergeable\":true}" > "$FIXTURE/pull.json"
  local c=${2:-success} e=${3:-success} e2e=""
  [ "$e" != none ] && e2e=",{\"name\":\"e2e\",\"status\":\"completed\",\"conclusion\":\"$e\",\"started_at\":\"2026-11-30T05:07:30Z\"}"
  echo "{\"check_runs\":[
    {\"name\":\"server-ci\",\"status\":\"completed\",\"conclusion\":\"$c\",\"started_at\":\"2026-11-30T05:07:30Z\"},
    {\"name\":\"web-ci\",\"status\":\"completed\",\"conclusion\":\"success\",\"started_at\":\"2026-11-30T05:07:30Z\"},
    {\"name\":\"image\",\"status\":\"completed\",\"conclusion\":\"success\",\"started_at\":\"2026-11-30T05:07:30Z\"}$e2e]}" > "$FIXTURE/runs.json"
  echo '{"check_suites":[{"created_at":"2026-11-30T05:07:21Z"}]}' > "$FIXTURE/suites.json"
  echo "$1" > "$FIXTURE/comments.json"
}
cm() { # cm <时间> <账号> <正文>
  printf '{"created_at":"2026-11-30T%s","user":{"login":"%s"},"body":"%s"}' "$1" "$2" "$3"
}
expect() { # expect <名字> <期望退出码> [<期望输出里出现的字>]
  local name=$1 want=$2 grepfor=${3:-} out rc=0
  out=$(PATH="$BIN:$PATH" bash "$SCRIPT" 7 --dry-run 2>&1) || rc=$?
  if [ "$rc" = "$want" ] && { [ -z "$grepfor" ] || grep -qF -- "$grepfor" <<<"$out"; }; then
    pass=$((pass + 1)); echo "ok   $name"
  else
    failn=$((failn + 1)); echo "FAIL $name（退出码 $rc，期望 $want）"; echo "$out" | sed 's/^/     /'
  fi
}

S=${SHA:0:7}
setup "[$(cm 05:30:00Z clawchitu "Codex 审核：通过（第 1 轮，$S）"),$(cm 05:31:00Z clawchitu "Opus 审核：通过（第 1 轮，$S）")]"
expect "两路通过、CI 绿 → 可以合并" 0 "可以合并"

setup "[$(cm 05:30:00Z clawchitu "Codex 审核：通过（第 1 轮，$S）"),$(cm 05:31:00Z clawchitu "Opus 审核：不通过（第 1 轮，$S）"),$(cm 05:40:00Z random-stranger "Opus 审核：通过（第 1 轮，$S）")]"
expect "陌生人发的通过不算" 1 "Opus 最后一条审核评论不是通过"

setup "[$(cm 05:30:00Z clawchitu "Codex 审核：通过（第 1 轮，$S）"),$(cm 05:31:00Z clawchitu "Opus 审核：通过（第 1 轮，$S）")]" failure
expect "CI 红 → 拒绝" 1 "server-ci 状态 completed/failure"

setup "[$(cm 05:30:00Z clawchitu "Codex 审核：通过（第 1 轮，$S）"),$(cm 05:31:00Z clawchitu "Opus 审核：通过（第 1 轮，$S）")]" success failure
expect "e2e 红 → 拒绝" 1 "e2e 状态 completed/failure"

setup "[$(cm 05:30:00Z clawchitu "Codex 审核：通过（第 1 轮，$S）"),$(cm 05:31:00Z clawchitu "Opus 审核：通过（第 1 轮，$S）")]" success none
expect "e2e 没运行 → 拒绝" 1 "e2e 在 head 上没有运行"

setup "[$(cm 05:00:00Z clawchitu "Codex 审核：通过（第 1 轮，$S）"),$(cm 05:31:00Z clawchitu "Opus 审核：通过（第 1 轮，$S）")]"
expect "审核评论早于 head → 拒绝" 1 "Codex 的审核评论都早于当前 head"

setup "[$(cm 05:30:00Z clawchitu "Codex 审核：通过（第 1 轮，$S）"),$(cm 05:31:00Z clawchitu "Opus 审核：不通过（第 1 轮，$S）"),$(cm 05:50:00Z clawchitu "Opus 审核：通过（第 2 轮，$S）")]"
expect "不通过之后再发通过 → 以最后一条为准" 0 "可以合并"

setup "[$(cm 05:30:00Z clawchitu "Codex 审核：通过（第 1 轮，aaaaaaa）"),$(cm 05:31:00Z clawchitu "Opus 审核：通过（第 1 轮，$S）")]"
expect "通过评论写的是旧 head 短号 → 拒绝" 1 "没写当前 head 短号"

setup "[$(cm 05:30:00Z clawchitu "Codex 审核：通过（第 1 轮，$S）")]"
expect "缺 Opus → 拒绝" 1 "没有「Opus 审核：通过」评论"

rm -rf "$BIN"
echo "通过 $pass，失败 $failn"
[ "$failn" = 0 ]
