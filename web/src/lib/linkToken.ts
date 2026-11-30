/** 链接形如 /set-password#<令牌>：令牌在 # 后面，浏览器不会发给服务器 */
export function tokenFromHash(hash: string): string {
  const raw = hash.startsWith('#') ? hash.slice(1) : hash
  return /^[\w-]{1,128}$/.test(raw) ? raw : ''
}
