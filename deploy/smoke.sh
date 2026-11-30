#!/usr/bin/env bash
# 发布后冒烟（本机跑，只读）：baoxiao 的 /healthz、/healthz/backup（503 只提醒）和首页、证书公开受信任、HTTP 跳 HTTPS、HSTS；元辉 api.yuanhuishop.cn 照常。
# 任何一项不对就退出码 1。
set -euo pipefail
B="${1:-https://baoxiao.yuanhuishop.cn}"
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
fail() { echo "失败：$*" >&2; exit 1; }
curl -fsS "$B/healthz" | grep -q '"ok":true' || fail "baoxiao /healthz"
echo "baoxiao /healthz 正常"
curl -fsS "$B/" | grep -q '出差报销小助手' || fail "baoxiao 首页"
echo "baoxiao 首页正常"
v=$(curl -sS -o /dev/null -w '%{ssl_verify_result}' "$B/healthz") && [ "$v" = 0 ] || fail "证书不是公开受信任（$v）"
echo "证书公开受信任"
[ "$(curl -s -o /dev/null -w '%{http_code}' "${B/https:/http:}/healthz")" = 308 ] || fail "HTTP 没有 308 到 HTTPS"
echo "HTTP → HTTPS 跳转正常"
curl -sSI "$B/healthz" | grep -qi '^strict-transport-security:' || fail "没有 HSTS 头"
echo "HSTS 头存在"
curl -sSI "$B/" | grep -qi "^content-security-policy:.*frame-ancestors 'none'" || fail "没有应用的 CSP"
echo "CSP 正常"
[ "$(curl -s -o /dev/null -w '%{http_code}' "$B/api/nope")" = 404 ] || fail "未知接口不是 404"
echo "未知接口 404"
# 备份健康（PR-E）：地址要通、不登录、给 JSON；还没备份过（刚上线）是 503，只提示不算失败，本机探测会盯着它
bk=$(curl -sS -D "$T/bk.h" -o "$T/bk.json" -w '%{http_code}' "$B/healthz/backup")
case "$bk" in
  200|503) grep -q '"ok":' "$T/bk.json" || fail "/healthz/backup 不是 JSON" ;;
  *) fail "/healthz/backup 是 $bk" ;;
esac
grep -qi '^cache-control: no-store' "$T/bk.h" || fail "/healthz/backup 没有 no-store"
grep -qi "^content-security-policy:.*frame-ancestors 'none'" "$T/bk.h" || fail "/healthz/backup 没有应用的 CSP"
if [ "$bk" = 200 ]; then echo "备份正常"; else echo "提醒：/healthz/backup 是 503：$(cat "$T/bk.json")"; fi
# 元辉不受影响
curl -fsS https://api.yuanhuishop.cn/healthz >/dev/null || fail "元辉 api.yuanhuishop.cn/healthz"
curl -fsS https://api.yuanhuishop.cn/v1/config >/dev/null || fail "元辉 /v1/config"
echo "元辉 api.yuanhuishop.cn 正常"
