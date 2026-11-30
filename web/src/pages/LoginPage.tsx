import { zodResolver } from '@hookform/resolvers/zod'
import { useState } from 'react'
import { useForm } from 'react-hook-form'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { useLogin } from '@/api/account'
import { safeNext } from '@/api/client'
import { Footer } from '@/components/Footer'
import { Icon } from '@/components/Icons'
import { Button } from '@/components/ui/button'
import { FieldError, Input, Label } from '@/components/ui/input'
import { loginErrorText } from '@/lib/messages'
import { loginSchema, type LoginForm } from '@/lib/validation'

export function LoginPage() {
  const [params] = useSearchParams()
  const navigate = useNavigate()
  const login = useLogin()
  const [showPw, setShowPw] = useState(false)
  const [forgot, setForgot] = useState(false)
  const form = useForm<LoginForm, unknown, { phone: string; password: string }>({
    resolver: zodResolver(loginSchema),
    defaultValues: { phone: '', password: '' },
  })
  const { errors } = form.formState

  const onSubmit = form.handleSubmit((v) =>
    login.mutate(v, { onSuccess: () => navigate(safeNext(params.get('next')), { replace: true }) }),
  )

  return (
    <div className="flex min-h-dvh flex-col bg-card">
      <div className="mx-auto w-full max-w-[420px] flex-1 px-6">
        <div className="pb-6 pt-14 text-center">
          <div className="mx-auto flex size-[76px] items-center justify-center rounded-3xl bg-primary text-white shadow-[0_10px_24px_rgba(15,123,100,.3)]">
            <Icon name="box" size={40} />
          </div>
          <h1 className="mt-[18px] text-[26px] font-bold">出差报销小助手</h1>
          <p className="mt-1.5 text-[15px] text-muted-foreground">平时随手记，月底一键出报销单</p>
        </div>
        <form onSubmit={onSubmit} noValidate>
          <Label htmlFor="phone">手机号</Label>
          <Input
            id="phone"
            type="tel"
            inputMode="numeric"
            autoComplete="username"
            placeholder="11 位手机号"
            aria-invalid={!!errors.phone}
            {...form.register('phone')}
          />
          <FieldError message={errors.phone?.message} />
          <Label htmlFor="password">密码</Label>
          <div className="relative">
            <Input
              id="password"
              type={showPw ? 'text' : 'password'}
              autoComplete="current-password"
              className="pr-16"
              aria-invalid={!!errors.password}
              {...form.register('password')}
            />
            <button
              type="button"
              className="absolute inset-y-0 right-0 min-w-14 px-3 text-[15px] text-muted-foreground"
              onClick={() => setShowPw((s) => !s)}
            >
              {showPw ? '隐藏' : '显示'}
            </button>
          </div>
          <FieldError message={errors.password?.message} />
          <div className="mb-5 mt-3.5 flex items-center justify-between text-[15px]">
            <span className="text-muted-foreground">登录后 30 天内免登录</span>
            <button type="button" className="min-h-11 text-muted-foreground" onClick={() => setForgot(true)}>
              忘记密码？
            </button>
          </div>
          {forgot && (
            <p className="mb-4 rounded-lg bg-muted px-3 py-2.5 text-[15px]" role="note">
              请联系管理员重置：管理员会发给你一条设置新密码的链接。
            </p>
          )}
          {login.isError && (
            <p role="alert" className="mb-4 rounded-lg bg-[#fef2f2] px-3 py-2.5 text-[15px] text-destructive">
              {loginErrorText(login.error)}
            </p>
          )}
          <Button type="submit" block disabled={login.isPending}>
            {login.isPending ? '登录中…' : '登录'}
          </Button>
        </form>
        <p className="mt-6 text-center text-[13.5px] leading-relaxed text-muted-foreground">
          没有账号？请联系管理员发设置密码链接。
          <br />
          本系统不开放注册。
        </p>
      </div>
      <Footer />
    </div>
  )
}
