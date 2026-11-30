/** 链接形如 /set-password#<令牌>：令牌在 # 后面，浏览器不会发给服务器 */
export function tokenFromHash(hash: string): string {
  const raw = hash.startsWith('#') ? hash.slice(1) : hash
  return /^[\w-]{1,128}$/.test(raw) ? raw : ''
}

/** 页面读到令牌后会把它从地址栏去掉；在本标签页的 sessionStorage 里留一份，刷新后还能用，设好密码或链接失效就删 */
export const LINK_TOKEN_KEY = 'bx_set_password_token'

type TokenStore = Pick<Storage, 'getItem' | 'setItem' | 'removeItem'>

function safeStore(): TokenStore | null {
  try {
    return typeof sessionStorage === 'undefined' ? null : sessionStorage
  } catch {
    return null // 有的浏览器隐私模式下访问 sessionStorage 会抛错
  }
}

/** 地址栏里有令牌就用它并记下；没有（刷新过）就用记下的那份；都没有返回 '' */
export function resolveLinkToken(hash: string, store: TokenStore | null = safeStore()): string {
  const fromHash = tokenFromHash(hash)
  try {
    if (fromHash) {
      store?.setItem(LINK_TOKEN_KEY, fromHash)
      return fromHash
    }
    return tokenFromHash(store?.getItem(LINK_TOKEN_KEY) ?? '')
  } catch {
    return fromHash
  }
}

export function forgetLinkToken(store: TokenStore | null = safeStore()): void {
  try {
    store?.removeItem(LINK_TOKEN_KEY)
  } catch {
    /* 存不了就算了 */
  }
}
