/*
 * 下载、分享按环境走不同的路（design.md 第 10 节、plan.md L3、O9）：
 * - 微信（/MicroMessenger/i）：拦文件下载、不能分享文件 → 顶部黄条，突出「复制下载链接」和单独下载 xlsx / docx；
 * - iOS Safari：点了先弹「要下载…吗」，点「下载」才存到「文件」App → 下载（模拟器实测），提示照这个说，不说「已存到」；
 *   加到主屏的独立窗口里链接下载存不下来，结果页改成分享（见 SettleResultPage）；
 * - 国产浏览器：下载后提示去「下载管理」里找；
 * - 电脑浏览器：只显示下载和单独下载。
 * 只做判断，不逐个适配（O9）；「复制下载链接」在所有手机环境里都留着兜底。
 */

export type Platform = 'wechat' | 'ios' | 'android' | 'desktop'

export interface Env {
  platform: Platform
  ios: boolean
  android: boolean
  wechat: boolean
  /** iOS 加到主屏后的独立窗口 */
  standalone: boolean
  /** 国产浏览器（华为、小米、OPPO、vivo 自带浏览器、UC、QQ 浏览器、夸克、百度、360、搜狗） */
  vendorBrowser: boolean
  mobile: boolean
}

const VENDOR = /HuaweiBrowser|HBPC|MiuiBrowser|XiaoMi\/MiuiBrowser|HeyTapBrowser|OppoBrowser|VivoBrowser|UCBrowser|UCWEB|MQQBrowser|Quark|baiduboxapp|baidubrowser|360SE|QihooBrowser|SogouMobileBrowser|SamsungBrowser/i

export function detectEnv(ua: string, opts: { maxTouchPoints?: number; standalone?: boolean } = {}): Env {
  const wechat = /MicroMessenger/i.test(ua)
  // iPadOS 13+ 的 Safari 默认报 Macintosh，用触点数认出来
  const ios = /iPhone|iPad|iPod/i.test(ua) || (/Macintosh/i.test(ua) && (opts.maxTouchPoints ?? 0) > 1)
  const android = /Android/i.test(ua)
  const mobile = ios || android || /Mobile/i.test(ua)
  const platform: Platform = wechat ? 'wechat' : ios ? 'ios' : android ? 'android' : mobile ? 'android' : 'desktop'
  return {
    platform,
    ios,
    android,
    wechat,
    standalone: ios && !!opts.standalone,
    vendorBrowser: !wechat && VENDOR.test(ua),
    mobile,
  }
}

export function currentEnv(): Env {
  if (typeof navigator === 'undefined') return detectEnv('')
  const nav = navigator as Navigator & { standalone?: boolean }
  const standalone = nav.standalone === true || (typeof window !== 'undefined' && window.matchMedia?.('(display-mode: standalone)').matches)
  return detectEnv(nav.userAgent, { maxTouchPoints: nav.maxTouchPoints, standalone })
}

/** 浏览器能不能分享文件（Web Share Level 2）。用一个空的 zip 试探，不用等真文件下载完 */
export function canShareFiles(): boolean {
  try {
    if (typeof navigator === 'undefined' || typeof navigator.canShare !== 'function' || typeof File === 'undefined') return false
    return navigator.canShare({ files: [new File([new Uint8Array(0)], 'x.zip', { type: 'application/zip' })] })
  } catch {
    return false
  }
}

/** 预先取好的分享文件最大多大：再大就不预取（手机内存），点「分享」时退回下载 */
export const SHARE_PREFETCH_MAX = 40 * 1024 * 1024

/** 下载之后给的提示；电脑和微信不给 */
export function afterDownloadHint(env: Env): string | null {
  if (env.wechat || env.platform === 'desktop') return null
  // 不能分享文件的老系统才会在独立窗口里点下载链接（见 SettleResultPage）：那边多半是空白页
  if (env.standalone) return '如果打开的是空白页，就关掉它，点「复制下载链接」，粘贴到 Safari 里打开下载。'
  if (env.ios) return '弹出「要下载…吗」时点「下载」，文件就存到「文件」App → 下载；zip 在「文件」里点一下就能解压。'
  if (env.vendorBrowser) return '如果找不到文件，到浏览器的「下载管理」里找。'
  return '文件在「下载」文件夹里；找不到就到浏览器的「下载管理」里看看。'
}
