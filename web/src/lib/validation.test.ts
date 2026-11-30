import { describe, expect, it } from 'vitest'
import { ApiError } from '@/api/client'
import { formatClock, formatDateTime, formatPhone } from './format'
import { loginErrorText } from './messages'
import { changePasswordSchema, headerSchema, loginSchema, newMemberSchema, passwordSchema, phoneSchema, setPasswordSchema } from './validation'

const msg = (r: { success: boolean; error?: { issues: { message: string }[] } }) => r.error?.issues[0]?.message

describe('手机号', () => {
  it('11 位 1 开头，去空格和短横线', () => {
    expect(phoneSchema.parse('138 0000 0001')).toBe('13800000001')
    expect(phoneSchema.parse('138-0000-0001')).toBe('13800000001')
    for (const bad of ['', '1380000000', '138000000012', '23800000001', '1380000000a']) {
      expect(msg(phoneSchema.safeParse(bad))).toBe('请输入 11 位手机号')
    }
  })
})

describe('密码规则', () => {
  it('至少 8 位、最多 128 位', () => {
    expect(msg(passwordSchema.safeParse('1234567'))).toBe('密码至少 8 位')
    expect(passwordSchema.safeParse('12345678').success).toBe(true)
    expect(msg(passwordSchema.safeParse('x'.repeat(129)))).toBe('密码最多 128 位')
  })
  it('设置密码：两次一致', () => {
    const base = { name: '测试', dept: '', password: 'abcdefgh' }
    expect(setPasswordSchema.safeParse({ ...base, confirm: 'abcdefgh' }).success).toBe(true)
    const r = setPasswordSchema.safeParse({ ...base, confirm: 'abcdefgx' })
    expect(msg(r)).toBe('两次输入的密码不一样')
    expect(r.error?.issues[0].path).toEqual(['confirm'])
  })
  it('改密码：新密码规则和两次一致', () => {
    expect(msg(changePasswordSchema.safeParse({ old_password: 'a', new_password: 'short', confirm: 'short' }))).toBe('密码至少 8 位')
    expect(msg(changePasswordSchema.safeParse({ old_password: '', new_password: 'abcdefgh', confirm: 'abcdefgh' }))).toBe('请输入原密码')
    expect(msg(changePasswordSchema.safeParse({ old_password: 'a', new_password: 'abcdefgh', confirm: 'x' }))).toBe('两次输入的密码不一样')
  })
  it('登录：密码不为空即可（旧密码规则可能不同），手机号照样校验', () => {
    expect(loginSchema.safeParse({ phone: '13800000001', password: 'x' }).success).toBe(true)
    expect(msg(loginSchema.safeParse({ phone: '13800000001', password: '' }))).toBe('请输入密码')
  })
})

describe('表头和新建成员', () => {
  it('表头去首尾空格，长度和服务端一致', () => {
    expect(headerSchema.parse({ name: ' 测试 ', dept: '', title: '', phone_display: '' }).name).toBe('测试')
    expect(msg(headerSchema.safeParse({ name: '名'.repeat(21), dept: '', title: '', phone_display: '' }))).toBe('姓名最多 20 个字')
    expect(headerSchema.safeParse({ name: '名'.repeat(20), dept: '', title: '', phone_display: '' }).success).toBe(true)
  })
  it('新建成员：姓名必填', () => {
    expect(msg(newMemberSchema.safeParse({ phone: '13800000001', name: '  ', is_admin: false }))).toBe('请填姓名')
    expect(newMemberSchema.parse({ phone: '138 0000 0001', name: '测试', is_admin: true })).toEqual({
      phone: '13800000001',
      name: '测试',
      is_admin: true,
    })
  })
})

describe('显示格式', () => {
  it('手机号分段、时间按上海时区', () => {
    expect(formatPhone('13912345678')).toBe('139 1234 5678')
    expect(formatClock('2026-11-30T02:15:00Z')).toBe('10:15')
    expect(formatDateTime('2026-11-30T16:05:00Z')).toBe('2026-12-01 00:05')
    expect(formatDateTime(null)).toBe('')
  })
  it('锁定提示带解锁时间', () => {
    const e = new ApiError(429, 'locked', '已锁定', { locked_until: '2026-11-30T10:15:00+08:00' })
    expect(loginErrorText(e)).toBe('已锁定，10:15 后再试')
    expect(loginErrorText(new ApiError(401, 'bad_credentials', '手机号或密码不对'))).toBe('手机号或密码不对')
  })
})
