/**
 * 生成存档用的 id（PR #8 Opus 建议 3）：同一个 id 重复提交，服务端返回已有那版（响应丢了再点不会多出一版）。
 * 但上次提交其实成功了、只是响应丢了，用户改了备注再点：同一个 id 会悄悄拿回旧备注的那版。
 * 所以记下上次用这个 id 提交时的备注，备注变了就换新 id（最多多出一版，旧版保留，符合 Q2）。
 */
export interface Attempt {
  id: string
  /** 用这个 id 提交过的备注；还没提交过是 null */
  remark: string | null
}

export function freshAttempt(newId: () => string): Attempt {
  return { id: newId(), remark: null }
}

/** 这次提交用的 id 和备注 */
export function attemptFor(prev: Attempt, remark: string, newId: () => string): Attempt {
  if (prev.remark === null || prev.remark === remark) return { id: prev.id, remark }
  return { id: newId(), remark }
}
