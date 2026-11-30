/*
 * 金额：前端只做「输入解析」和「显示格式」，不用浮点算钱。
 * - 提交给服务端的是规范化后的字符串（"450.50"），服务端用 Decimal 再校验一遍；
 * - 「保存 · 共 ¥X」这种对用户输入的加总用整数分（cents）算；补贴、合计一律来自接口。
 */

export const AMOUNT_MAX_CENTS = 100_000_000 * 100 - 1 // 和服务端一致：单项小于 1 亿

export type AmountParse = { ok: true; value: string; cents: number } | { ok: false; error: string }

/** 全角数字、全角小数点、全角逗号转半角 */
function toHalfWidth(s: string): string {
  return s.replace(/[０-９]/g, (c) => String.fromCharCode(c.charCodeAt(0) - 0xfee0)).replace(/[．。]/g, '.').replace(/[，]/g, ',')
}

/**
 * 解析一个金额框：
 * - 空串（或只有空格）→ 0，value 为 ''（服务端按 0 处理）；
 * - 允许千分位逗号（1,234.5）、全角数字（０.５）、首尾空格、前面的 ¥；
 * - 负数、超过两位小数、不是数字、太大一律报错。
 */
export function parseAmount(raw: string): AmountParse {
  let s = toHalfWidth(raw).trim().replace(/^[¥￥]\s*/, '')
  if (s === '') return { ok: true, value: '', cents: 0 }
  if (s.startsWith('-') || s.startsWith('−')) return { ok: false, error: '不能是负数' }
  if (/^\d{1,3}(,\d{3})+(\.\d*)?$/.test(s)) s = s.replace(/,/g, '')
  if (s.startsWith('.')) s = '0' + s
  const m = /^(\d+)(?:\.(\d*))?$/.exec(s)
  if (!m) return { ok: false, error: '请填数字' }
  const [, int, frac = ''] = m
  if (frac.length > 2) return { ok: false, error: '最多两位小数' }
  const intPart = int.replace(/^0+(?=\d)/, '')
  if (intPart.length > 8) return { ok: false, error: '金额太大了' }
  const cents = Number(intPart) * 100 + Number((frac + '00').slice(0, 2))
  if (cents > AMOUNT_MAX_CENTS) return { ok: false, error: '金额太大了' }
  return { ok: true, value: `${intPart}.${(frac + '00').slice(0, 2)}`, cents }
}

/** 整数分 → "1234.50" */
export function centsToString(cents: number): string {
  const neg = cents < 0
  const abs = Math.abs(Math.round(cents))
  const s = `${Math.floor(abs / 100)}.${String(abs % 100).padStart(2, '0')}`
  return neg ? `-${s}` : s
}

/** 服务端给的金额字符串（"1234.5"、"1234.50"、"-3"）→ "¥1,234.50"；symbol=false 时不带 ¥ */
export function formatMoney(value: string | null | undefined, { symbol = true }: { symbol?: boolean } = {}): string {
  const s = (value ?? '').trim()
  const m = /^(-)?(\d+)(?:\.(\d+))?$/.exec(s)
  if (!m) return symbol ? '¥0.00' : '0.00'
  const [, neg, int, frac = ''] = m
  const grouped = int.replace(/^0+(?=\d)/, '').replace(/\B(?=(\d{3})+(?!\d))/g, ',')
  const out = `${grouped}.${(frac + '00').slice(0, 2)}`
  return `${neg ? '-' : ''}${symbol ? '¥' : ''}${out}`
}

/** 表格里的金额：0 写「-」（和报销单一样），其余 1,234.50 */
export function formatCell(value: string): string {
  return /^0+(\.0+)?$/.test(value.trim()) ? '-' : formatMoney(value, { symbol: false })
}

/** 整数元显示（首页小卡片）：「4,546」，有角分时照常两位 */
export function formatShort(value: string): string {
  const full = formatMoney(value, { symbol: false })
  return full.endsWith('.00') ? full.slice(0, -3) : full
}
