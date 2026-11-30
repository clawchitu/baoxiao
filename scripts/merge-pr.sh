#!/usr/bin/env bash
# 合并 PR 的唯一入口（规则见 REVIEW.md 12.7）。main 另有 GitHub 分支保护兜底（必须 PR、server-ci / web-ci 必须绿）。
#
# 用法：scripts/merge-pr.sh <PR号> [--dry-run]
#
# 合并条件（缺一样就拒绝）：
#   1. PR 是 open、不是草稿、没有冲突，目标分支是 main。
#   2. server-ci、web-ci：PR 当前 head 上最近一次运行必须成功。
#   3. image：head 上必须成功（每个 PR 都会触发；镜像构建和空闲内存验收在这里）。
#   3b. e2e：head 上必须成功（Playwright 手机 WebKit + 电脑 Chromium 跑主流程，web 工作流里，每个 PR 都会触发）。
#   4. PR 评论里，在当前 head 推上来之后，有以「Codex 审核：通过」开头的评论和以「Opus 审核：通过」开头的评论。
#      只认评审账号（REVIEWER，默认 clawchitu）发的评论：仓库是公开的，别人发的「审核：通过」不算（PR #1 Codex 建议 1）。
#      每一方以最后一条「X 审核：」开头的评论为准（后来又写了「不通过」就不算过）。有新提交后旧的通过作废。
#   合并方式：squash，--match-head-commit 防止检查和合并之间有人再推。
set -euo pipefail

REPO="${REPO:-clawchitu/baoxiao}"
REVIEWER="${REVIEWER:-clawchitu}"
pr="${1:-}"
dry=0
shift || true
for a in "$@"; do
  case "$a" in
    --dry-run) dry=1 ;;
    *) echo "不认识的参数：$a" >&2; exit 2 ;;
  esac
done
if ! [[ "$pr" =~ ^[0-9]+$ ]]; then
  echo "用法：$0 <PR号> [--dry-run]" >&2
  exit 2
fi

fail=0
ok()  { echo "  [通过] $*"; }
bad() { echo "  [拒绝] $*"; fail=1; }

echo "检查 $REPO#$pr"

info=$(gh api "repos/$REPO/pulls/$pr")
state=$(jq -r .state <<<"$info")
draft=$(jq -r .draft <<<"$info")
base=$(jq -r .base.ref <<<"$info")
sha=$(jq -r .head.sha <<<"$info")
echo "  head = $sha"

[ "$state" = "open" ] && ok "PR 是 open" || bad "PR 状态是 $state"
[ "$draft" = "false" ] && ok "不是草稿" || bad "PR 是草稿"
[ "$base" = "main" ] && ok "目标分支 main" || bad "目标分支是 $base，不是 main"

# mergeable 由 GitHub 异步计算，可能先是 null，等一会儿
mergeable=null
for _ in 1 2 3 4 5; do
  mergeable=$(gh api "repos/$REPO/pulls/$pr" --jq 'if .mergeable == null then "null" else (.mergeable | tostring) end')
  [ "$mergeable" != "null" ] && break
  sleep 2
done
[ "$mergeable" = "true" ] && ok "没有冲突" || bad "GitHub 报告不可合并（mergeable=$mergeable）"

# ---- CI ----
runs=$(gh api --paginate "repos/$REPO/commits/$sha/check-runs?per_page=100" --jq '.check_runs[] | {name, status, conclusion, started_at}' | jq -s .)

latest_run() {
  jq -r --arg n "$1" '[.[] | select(.name == $n)] | sort_by(.started_at) | last | if . == null then "" else "\(.status)/\(.conclusion)" end' <<<"$runs"
}

check_ci() {
  local name="$1" needed="$2" r
  r=$(latest_run "$name")
  if [ -z "$r" ]; then
    if [ "$needed" = 1 ]; then bad "$name 在 head 上没有运行"; else ok "$name 没触发，不需要"; fi
  elif [ "$r" = "completed/success" ]; then
    ok "$name 成功"
  else
    bad "$name 状态 $r"
  fi
}
check_ci server-ci 1
check_ci web-ci 1
check_ci image 1
check_ci e2e 1

# ---- 评审评论 ----
# 「当前 head 推上来的时间」：取 head 提交上最早的 check suite 创建时间；拿不到就退回用提交时间。
pushed_at=$(gh api "repos/$REPO/commits/$sha/check-suites" --jq '[.check_suites[].created_at] | min // empty')
if [ -z "$pushed_at" ]; then
  pushed_at=$(gh api "repos/$REPO/commits/$sha" --jq '.commit.committer.date')
fi
echo "  head 推送时间约 $pushed_at"

comments=$(gh api --paginate "repos/$REPO/issues/$pr/comments?per_page=100" --jq '.[] | {created_at, body, user: .user.login}' \
  | jq -s --arg r "$REVIEWER" '[.[] | select(.user == $r)]')

last_review() {
  jq -r --arg who "$1" --arg t "$pushed_at" '
    [ .[] | select(.created_at > $t)
          | .body |= sub("^\\s+"; "")
          | select(.body | startswith($who + " 审核："))
    ] | sort_by(.created_at) | last | if . == null then "" else .body end' <<<"$comments"
}

check_review() {
  local who="$1" last stale
  last=$(last_review "$who")
  if [ -z "$last" ]; then
    stale=$(jq -r --arg who "$who" '[.[] | select((.body | sub("^\\s+"; "")) | startswith($who + " 审核："))] | length' <<<"$comments")
    if [ "$stale" -gt 0 ]; then bad "$who 的审核评论都早于当前 head，需要重审"; else bad "没有「$who 审核：通过」评论"; fi
  elif [[ "$last" == "$who 审核：通过"* ]]; then
    # 第一行要写明审的是当前 head（「（第 N 轮，<head 短号>）」）：评审还在审旧 head 时作者推了新提交，
    # 之后才发出的通过评论不能算到新 head 上（PR #1 Opus 建议 1）
    if [[ "$(head -n1 <<<"$last")" == *"${sha:0:7}"* ]]; then
      ok "$who 审核：通过"
    else
      bad "$who 的通过评论第一行没写当前 head 短号 ${sha:0:7}（审的是旧提交？）"
    fi
  else
    bad "$who 最后一条审核评论不是通过：$(head -n1 <<<"$last" | head -c 80)"
  fi
}
check_review Codex
check_review Opus

if [ "$fail" -ne 0 ]; then
  echo "结论：不能合并"
  exit 1
fi
if [ "$dry" -eq 1 ]; then
  echo "结论：可以合并（--dry-run，未合并）"
  exit 0
fi
echo "结论：可以合并，开始 squash 合并"
gh pr merge "$pr" --repo "$REPO" --squash --delete-branch --match-head-commit "$sha"
