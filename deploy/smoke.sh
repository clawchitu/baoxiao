#!/usr/bin/env bash
# 发布后冒烟（本机跑，只读）：baoxiao 的 /healthz 和首页、证书公开受信任、HTTP 跳 HTTPS、HSTS；元辉 api.yuanhuishop.cn 照常。
set -euo pipefail
B="${1:-https://baoxiao.yuanhuishop.cn}"
curl -fsS "$B/healthz" | grep -q '"ok":true' && echo "baoxiao /healthz 正常"
curl -fsS "$B/" | grep -q '出差报销小助手' && echo "baoxiao 首页正常"
curl -sS -o /dev/null -w '证书校验：%{ssl_verify_result}（0 = 公开受信任）\n' "$B/healthz"
[ "$(curl -s -o /dev/null -w '%{http_code}' "${B/https:/http:}/healthz")" = 308 ] && echo "HTTP → HTTPS 跳转正常" || { echo "失败：HTTP 没有跳 HTTPS" >&2; exit 1; }
curl -sSI "$B/healthz" | grep -qi '^strict-transport-security:' && echo "HSTS 头存在" || { echo "失败：没有 HSTS 头" >&2; exit 1; }
[ "$(curl -s -o /dev/null -w '%{http_code}' "$B/api/nope")" = 404 ] && echo "未知接口 404"
# 元辉不受影响
curl -fsS https://api.yuanhuishop.cn/healthz >/dev/null && echo "元辉 api.yuanhuishop.cn/healthz 正常"
curl -fsS https://api.yuanhuishop.cn/v1/config >/dev/null && echo "元辉 /v1/config 正常"
