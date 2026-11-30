/** 表单校验（和服务端规则一致：app/users.py、app/auth/passwords.py） */
import { z } from 'zod'

export const PASSWORD_MIN = 8
export const PASSWORD_MAX = 128
export const HEADER_LIMITS = { name: 20, dept: 40, title: 40, phone_display: 30 } as const

/** 去掉空格和短横线后的 11 位、1 开头的手机号 */
export function normalizePhone(raw: string): string {
  return raw.replace(/[\s-]/g, '')
}

export const phoneSchema = z
  .string()
  .transform(normalizePhone)
  .refine((p) => /^1\d{10}$/.test(p), '请输入 11 位手机号')

export const passwordSchema = z
  .string()
  .min(PASSWORD_MIN, `密码至少 ${PASSWORD_MIN} 位`)
  .max(PASSWORD_MAX, `密码最多 ${PASSWORD_MAX} 位`)

export const loginSchema = z.object({
  phone: phoneSchema,
  password: z.string().min(1, '请输入密码').max(PASSWORD_MAX, `密码最多 ${PASSWORD_MAX} 位`),
})

const limited = (label: string, max: number) => z.string().trim().max(max, `${label}最多 ${max} 个字`)

export const setPasswordSchema = z
  .object({
    name: limited('姓名', HEADER_LIMITS.name),
    dept: limited('部门', HEADER_LIMITS.dept),
    password: passwordSchema,
    confirm: z.string(),
  })
  .refine((v) => v.password === v.confirm, { message: '两次输入的密码不一样', path: ['confirm'] })

export const changePasswordSchema = z
  .object({
    old_password: z.string().min(1, '请输入原密码'),
    new_password: passwordSchema,
    confirm: z.string(),
  })
  .refine((v) => v.new_password === v.confirm, { message: '两次输入的密码不一样', path: ['confirm'] })

export const headerSchema = z.object({
  name: limited('姓名', HEADER_LIMITS.name),
  dept: limited('部门', HEADER_LIMITS.dept),
  title: limited('职务', HEADER_LIMITS.title),
  phone_display: limited('电话', HEADER_LIMITS.phone_display),
})

export const newMemberSchema = z.object({
  phone: phoneSchema,
  name: z.string().trim().min(1, '请填姓名').max(HEADER_LIMITS.name, `姓名最多 ${HEADER_LIMITS.name} 个字`),
  is_admin: z.boolean(),
})

export type LoginForm = z.input<typeof loginSchema>
export type SetPasswordForm = z.input<typeof setPasswordSchema>
export type ChangePasswordForm = z.input<typeof changePasswordSchema>
export type HeaderForm = z.input<typeof headerSchema>
export type NewMemberForm = z.input<typeof newMemberSchema>
