import { zodResolver } from '@hookform/resolvers/zod'
import { useEffect, useState } from 'react'
import { useForm } from 'react-hook-form'
import { useNavigate } from 'react-router-dom'
import { useLinkInfo, useSetPassword } from '@/api/account'
import { errorMessage, isApiError } from '@/api/client'
import { Footer } from '@/components/Footer'
import { ErrorCard, Loading } from '@/components/States'
import { Button } from '@/components/ui/button'
import { Card, CardHint } from '@/components/ui/card'
import { FieldError, Input, Label } from '@/components/ui/input'
import { formatPhone } from '@/lib/format'
import { forgetLinkToken, resolveLinkToken } from '@/lib/linkToken'
import { PASSWORD_MIN, setPasswordSchema, type SetPasswordForm } from '@/lib/validation'

export function SetPasswordPage() {
  // 地址栏里的令牌读到后记在本标签页的 sessionStorage，刷新后还能用（设好密码或链接失效就删）
  const [token] = useState(() => resolveLinkToken(window.location.hash))
  useEffect(() => {
    // 读到以后把 # 后面的令牌从地址栏和浏览历史里拿掉
    if (window.location.hash) window.history.replaceState(window.history.state, '', window.location.pathname)
  }, [])
  if (!token)
    return (
      <div className="flex min-h-dvh flex-col bg-card">
        <div className="mx-auto w-full max-w-[420px] flex-1 px-6 pt-10">
          <Card className="mt-10 text-center">
            <p className="text-lg font-semibold">请回到微信重新点开链接</p>
            <CardHint className="mt-2">这一页要从管理员发来的设置密码链接打开；链接还在微信聊天里，点一下就行。</CardHint>
          </Card>
        </div>
        <Footer />
      </div>
    )
  return <SetPasswordWithToken token={token} />
}

function SetPasswordWithToken({ token }: { token: string }) {
  const info = useLinkInfo(token)
  useEffect(() => {
    if (info.isError && isApiError(info.error, 404)) forgetLinkToken()
  }, [info.isError, info.error])
  return (
    <div className="flex min-h-dvh flex-col bg-card">
      <div className="mx-auto w-full max-w-[420px] flex-1 px-6 pt-10">
        {info.isPending ? (
          <Loading />
        ) : info.isError ? (
          isApiError(info.error, 404) ? (
            <Card className="mt-10 text-center">
              <p className="text-lg font-semibold">链接已失效，请联系管理员重新发</p>
              <CardHint className="mt-2">设置密码的链接 7 天内有效，只能用一次；管理员重新发过的话，旧链接也会失效。</CardHint>
            </Card>
          ) : (
            <ErrorCard error={info.error} onRetry={() => info.refetch()} />
          )
        ) : (
          <SetPasswordForm token={token} info={info.data} />
        )}
      </div>
      <Footer />
    </div>
  )
}

function SetPasswordForm({ token, info }: { token: string; info: NonNullable<ReturnType<typeof useLinkInfo>['data']> }) {
  const navigate = useNavigate()
  const setPw = useSetPassword(token)
  const isSetup = info.purpose === 'setup'
  const form = useForm<SetPasswordForm>({
    resolver: zodResolver(setPasswordSchema),
    defaultValues: { name: info.name, dept: info.dept, password: '', confirm: '' },
  })
  const { errors } = form.formState
  useEffect(() => {
    if (setPw.isError && isApiError(setPw.error, 404)) form.setError('root', { message: '链接已失效，请联系管理员重新发' })
  }, [setPw.isError, setPw.error, form])

  const onSubmit = form.handleSubmit((v) =>
    setPw.mutate(
      isSetup ? { password: v.password, name: v.name, dept: v.dept } : { password: v.password },
      {
        onSuccess: () => {
          forgetLinkToken()
          navigate('/', { replace: true })
        },
      },
    ),
  )
  return (
    <form onSubmit={onSubmit} noValidate>
      <h1 className="text-[26px] font-bold">{isSetup ? '设置密码' : '重新设置密码'}</h1>
      <p className="mt-1.5 text-[15px] text-muted-foreground">
        账号 <span className="tabular-nums">{formatPhone(info.phone)}</span>，设好后直接登录。
      </p>
      {isSetup && (
        <>
          <Label htmlFor="name">姓名</Label>
          <Input id="name" autoComplete="name" aria-invalid={!!errors.name} {...form.register('name')} />
          <FieldError message={errors.name?.message} />
          <Label htmlFor="dept">部门</Label>
          <Input id="dept" placeholder="例如：技术服务部" aria-invalid={!!errors.dept} {...form.register('dept')} />
          <FieldError message={errors.dept?.message} />
        </>
      )}
      <Label htmlFor="password">新密码</Label>
      <Input
        id="password"
        type="password"
        autoComplete="new-password"
        placeholder={`至少 ${PASSWORD_MIN} 位`}
        aria-invalid={!!errors.password}
        {...form.register('password')}
      />
      <FieldError message={errors.password?.message} />
      <Label htmlFor="confirm">再输一次</Label>
      <Input id="confirm" type="password" autoComplete="new-password" aria-invalid={!!errors.confirm} {...form.register('confirm')} />
      <FieldError message={errors.confirm?.message} />
      {(errors.root || (setPw.isError && !isApiError(setPw.error, 404))) && (
        <p role="alert" className="mt-4 rounded-lg bg-[#fef2f2] px-3 py-2.5 text-[15px] text-destructive">
          {errors.root?.message ?? errorMessage(setPw.error)}
        </p>
      )}
      <Button type="submit" block className="mt-6" disabled={setPw.isPending}>
        {setPw.isPending ? '保存中…' : '设置密码并登录'}
      </Button>
    </form>
  )
}
