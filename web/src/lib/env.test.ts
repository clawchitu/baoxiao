import { describe, expect, it } from 'vitest'
import { afterDownloadHint, detectEnv } from './env'

const UA = {
  iosSafari: 'Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1',
  iosWechat:
    'Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 MicroMessenger/8.0.50(0x1800322d) NetType/WIFI Language/zh_CN',
  androidWechat:
    'Mozilla/5.0 (Linux; Android 14; V2309A Build/UP1A; wv) AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/122.0.6261.120 Mobile Safari/537.36 XWEB/1220099 MMWEBSDK/20240404 MMWEBID/1 MicroMessenger/8.0.49.2600(0x2800313D) WeChat/arm64 Weixin NetType/WIFI Language/zh_CN ABI/arm64',
  androidChrome: 'Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Mobile Safari/537.36',
  huawei:
    'Mozilla/5.0 (Linux; Android 12; HarmonyOS; NOH-AN00; HMSCore 6.13.0.302) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/114.0.5735.196 HuaweiBrowser/14.0.6.300 Mobile Safari/537.36',
  ipad: 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Safari/605.1.15',
  desktop: 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36',
}

describe('detectEnv', () => {
  it('微信（iOS、安卓）', () => {
    for (const ua of [UA.iosWechat, UA.androidWechat]) {
      const e = detectEnv(ua)
      expect(e.platform).toBe('wechat')
      expect(e.wechat).toBe(true)
      expect(e.vendorBrowser).toBe(false)
      expect(afterDownloadHint(e)).toBeNull()
    }
    expect(detectEnv(UA.iosWechat).ios).toBe(true)
    expect(detectEnv(UA.androidWechat).android).toBe(true)
  })
  it('iOS Safari、加到主屏', () => {
    expect(detectEnv(UA.iosSafari).platform).toBe('ios')
    expect(detectEnv(UA.iosSafari).standalone).toBe(false)
    expect(detectEnv(UA.iosSafari, { standalone: true }).standalone).toBe(true)
    expect(afterDownloadHint(detectEnv(UA.iosSafari))).toContain('「文件」App → 下载')
    expect(afterDownloadHint(detectEnv(UA.iosSafari))).not.toContain('已存到')
    expect(afterDownloadHint(detectEnv(UA.iosSafari, { standalone: true }))).toContain('复制下载链接')
  })
  it('iPadOS 报 Macintosh：按触点数认成 iOS', () => {
    expect(detectEnv(UA.ipad, { maxTouchPoints: 5 }).platform).toBe('ios')
    expect(detectEnv(UA.ipad, { maxTouchPoints: 0 }).platform).toBe('desktop')
  })
  it('安卓 Chrome、国产浏览器', () => {
    expect(detectEnv(UA.androidChrome).platform).toBe('android')
    expect(detectEnv(UA.androidChrome).vendorBrowser).toBe(false)
    const hw = detectEnv(UA.huawei)
    expect(hw.vendorBrowser).toBe(true)
    expect(afterDownloadHint(hw)).toContain('下载管理')
  })
  it('电脑', () => {
    const e = detectEnv(UA.desktop)
    expect(e.platform).toBe('desktop')
    expect(e.mobile).toBe(false)
    expect(afterDownloadHint(e)).toBeNull()
  })
})
