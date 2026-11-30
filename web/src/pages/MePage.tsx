import { zodResolver } from '@hookform/resolvers/zod'
import { useState, type FormEvent } from 'react'
import { useForm } from 'react-hook-form'
import { Link } from 'react-router-dom'
import { toast } from 'sonner'
import { useChangePassword, useSaveHeader, type Me } from '@/api/account'
import { useCarRate, useSaveCarRate } from '@/api/car'
import { errorMessage, isApiError } from '@/api/client'
import { Footer } from '@/components/Footer'
import { Icon, type IconName } from '@/components/Icons'
import { LogoutButton } from '@/components/LogoutDialog'
import { PageHeader } from '@/components/Shell'
import { Button } from '@/components/ui/button'
import { Card, CardHint, CardTitle } from '@/components/ui/card'
import { Dialog, DialogClose, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import { FieldError, Input, Label } from '@/components/ui/input'
import { formatPhone } from '@/lib/format'
import { changePasswordSchema, headerSchema, PASSWORD_MIN, type ChangePasswordForm, type HeaderForm } from '@/lib/validation'

export function MePage({ me }: { me: Me }) {
  const [pwOpen, setPwOpen] = useState(false)
  const [rateOpen, setRateOpen] = useState(false)
  const rate = useCarRate()
  return (
    <>
      <PageHeader title="我的" />
      <div className="lg:grid lg:max-w-[880px] lg:grid-cols-[minmax(0,1fr)_320px] lg:items-start lg:gap-5">
        <div>
          <Card className="mb-3 flex items-center gap-3.5">
            <div className="flex size-14 flex-none items-center justify-center rounded-[18px] bg-primary text-2xl font-bold text-white">
              {(me.name || '我').slice(0, 1)}
            </div>
            <div className="min-w-0">
              <b className="block truncate text-[19px]">{me.name || '还没填姓名'}</b>
              <span className="text-sm tabular-nums text-muted-foreground">{formatPhone(me.phone)}</span>
            </div>
          </Card>
          <HeaderCard me={me} />
        </div>
        <div>
          <Card className="mb-3 py-1">
            <MenuItem
              icon="car"
              title="车补标准"
              sub={me.is_admin ? '管理员可改，对所有人生效' : '由管理员设置，对所有人生效'}
              value={rate.data ? `${rate.data.rate} 元/公里` : '…'}
              onClick={me.is_admin ? () => setRateOpen(true) : undefined}
              testid="car-rate-item"
            />
            <MenuItem icon="key" title="修改密码" onClick={() => setPwOpen(true)} />
            <MenuItem icon="file" title="使用说明" sub="登录、加到主屏、微信里下载、补贴和车补口径" to="/me/help" testid="help-item" />
            {me.is_admin && <MenuItem icon="team" title="成员管理" sub="仅管理员可见 · 建号、停用、重置密码" to="/admin/users" />}
          </Card>
          <LogoutButton big />
          <Footer />
        </div>
      </div>
      <ChangePasswordDialog open={pwOpen} onOpenChange={setPwOpen} />
      {me.is_admin && rate.data && <CarRateDialog key={rate.data.rate} current={rate.data.rate} open={rateOpen} onOpenChange={setRateOpen} />}
    </>
  )
}

function MenuItem({
  icon,
  title,
  sub,
  value,
  to,
  onClick,
  testid,
}: {
  icon: IconName
  title: string
  sub?: string
  value?: string
  to?: string
  onClick?: () => void
  testid?: string
}) {
  const body = (
    <>
      <span className="flex size-[42px] flex-none items-center justify-center rounded-[10px] bg-[#f1f2f4] text-[#4b5563]">
        <Icon name={icon} />
      </span>
      <span className="min-w-0 flex-1 text-left">
        <b className="block text-base">{title}</b>
        {sub && <span className="text-[13.5px] text-muted-foreground">{sub}</span>}
      </span>
      {value && <span className="flex-none text-base font-semibold tabular-nums">{value}</span>}
      {(to || onClick) && <Icon name="chev" size={18} className="text-[#a1a1aa]" />}
    </>
  )
  const cls = 'flex min-h-[60px] w-full items-center gap-3 border-t border-[#f0f1f3] py-3 first:border-t-0'
  if (!to && !onClick)
    return (
      <div className={cls} data-testid={testid}>
        {body}
      </div>
    )
  return to ? (
    <Link to={to} className={cls} data-testid={testid}>
      {body}
    </Link>
  ) : (
    <button type="button" className={cls} onClick={onClick} data-testid={testid}>
      {body}
    </button>
  )
}

function HeaderCard({ me }: { me: Me }) {
  const save = useSaveHeader()
  const form = useForm<HeaderForm>({
    resolver: zodResolver(headerSchema),
    defaultValues: { name: me.name, dept: me.dept, title: me.title, phone_display: me.phone_display },
  })
  const { errors } = form.formState
  const onSubmit = form.handleSubmit((v) =>
    save.mutate(v as Required<HeaderForm>, {
      onSuccess: (saved) => {
        form.reset({ name: saved.name, dept: saved.dept, title: saved.title, phone_display: saved.phone_display })
        toast.success('表头已保存')
      },
    }),
  )
  return (
    <Card className="mb-3">
      <form onSubmit={onSubmit} noValidate>
        <CardTitle>报销单表头</CardTitle>
        <CardHint className="-mt-1 mb-1">设置一次，以后每张报销单自动带出。</CardHint>
        <Label htmlFor="h-name">员工姓名</Label>
        <Input id="h-name" aria-invalid={!!errors.name} {...form.register('name')} />
        <FieldError message={errors.name?.message} />
        <Label htmlFor="h-dept">部门</Label>
        <Input id="h-dept" aria-invalid={!!errors.dept} {...form.register('dept')} />
        <FieldError message={errors.dept?.message} />
        <div className="grid grid-cols-2 gap-2.5">
          <div>
            <Label htmlFor="h-title">职务</Label>
            <Input id="h-title" aria-invalid={!!errors.title} {...form.register('title')} />
            <FieldError message={errors.title?.message} />
          </div>
          <div>
            <Label htmlFor="h-phone">联系电话</Label>
            <Input id="h-phone" type="tel" className="text-base" aria-invalid={!!errors.phone_display} {...form.register('phone_display')} />
            <FieldError message={errors.phone_display?.message} />
          </div>
        </div>
        <CardHint className="mt-2">姓名、部门两张单都用；职务、电话只填在车补单上。</CardHint>
        <Button type="submit" size="sm" block className="mt-3.5" disabled={save.isPending}>
          {save.isPending ? '保存中…' : '保存表头'}
        </Button>
      </form>
    </Card>
  )
}

function ChangePasswordDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (v: boolean) => void }) {
  const change = useChangePassword()
  const form = useForm<ChangePasswordForm>({
    resolver: zodResolver(changePasswordSchema),
    defaultValues: { old_password: '', new_password: '', confirm: '' },
  })
  const { errors } = form.formState
  const close = (v: boolean) => {
    if (!v) {
      form.reset()
      change.reset()
    }
    onOpenChange(v)
  }
  const onSubmit = form.handleSubmit((v) =>
    change.mutate(
      { old_password: v.old_password, new_password: v.new_password },
      {
        onSuccess: () => {
          toast.success('密码已修改，其他设备需要重新登录')
          close(false)
        },
        onError: (e) => {
          if (isApiError(e) && e.code === 'wrong_password') form.setError('old_password', { message: e.message })
          else form.setError('root', { message: errorMessage(e) })
        },
      },
    ),
  )
  return (
    <Dialog open={open} onOpenChange={close}>
      <DialogContent>
        <form onSubmit={onSubmit} noValidate>
          <DialogTitle>修改密码</DialogTitle>
          <DialogDescription>改完以后，其他手机和电脑上的登录会失效。</DialogDescription>
          <Label htmlFor="pw-old">原密码</Label>
          <Input id="pw-old" type="password" autoComplete="current-password" aria-invalid={!!errors.old_password} {...form.register('old_password')} />
          <FieldError message={errors.old_password?.message} />
          <Label htmlFor="pw-new">新密码</Label>
          <Input
            id="pw-new"
            type="password"
            autoComplete="new-password"
            placeholder={`至少 ${PASSWORD_MIN} 位`}
            aria-invalid={!!errors.new_password}
            {...form.register('new_password')}
          />
          <FieldError message={errors.new_password?.message} />
          <Label htmlFor="pw-confirm">再输一次</Label>
          <Input id="pw-confirm" type="password" autoComplete="new-password" aria-invalid={!!errors.confirm} {...form.register('confirm')} />
          <FieldError message={errors.confirm?.message} />
          <FieldError message={errors.root?.message} />
          <div className="mt-5 grid grid-cols-2 gap-2.5">
            <DialogClose asChild>
              <Button variant="ghost">取消</Button>
            </DialogClose>
            <Button type="submit" disabled={change.isPending}>
              {change.isPending ? '保存中…' : '确认修改'}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  )
}

/** 车补标准（仅管理员）：> 0、最多两位小数。改了以后预览和新算的金额都用新标准，已生成的存档不动（L6-13）。 */
function CarRateDialog({ current, open, onOpenChange }: { current: string; open: boolean; onOpenChange: (v: boolean) => void }) {
  const save = useSaveCarRate()
  const [value, setValue] = useState(current)
  const [error, setError] = useState<string | null>(null)
  const close = (v: boolean) => {
    if (!v) {
      setValue(current)
      setError(null)
      save.reset()
    }
    onOpenChange(v)
  }
  const onSubmit = (ev: FormEvent) => {
    ev.preventDefault()
    const s = value.trim()
    if (!/^\d{1,3}(\.\d{1,2})?$/.test(s) || Number(s) <= 0) {
      setError(/^\d+\.\d{3,}$/.test(s) ? '车补标准最多两位小数' : '车补标准要填 0.01 到 999.99 之间的数字')
      return
    }
    save.mutate(s, {
      onSuccess: (r) => {
        toast.success(`车补标准已改成 ${r.rate} 元/公里`)
        onOpenChange(false)
      },
      onError: (e) => setError(errorMessage(e)),
    })
  }
  return (
    <Dialog open={open} onOpenChange={close}>
      <DialogContent>
        <form onSubmit={onSubmit} noValidate>
          <DialogTitle>车补标准</DialogTitle>
          <DialogDescription>对所有人生效。改了以后，预览和重新生成都按新标准算；已经生成的存档不变。</DialogDescription>
          <Label htmlFor="car-rate">每公里多少元</Label>
          <div className="relative">
            <Input
              id="car-rate"
              inputMode="decimal"
              autoComplete="off"
              className="pr-20 tabular-nums"
              value={value}
              aria-invalid={!!error}
              onChange={(ev) => setValue(ev.target.value)}
            />
            <span className="pointer-events-none absolute right-3.5 top-1/2 -translate-y-1/2 text-muted-foreground">元/公里</span>
          </div>
          <FieldError message={error ?? undefined} />
          <div className="mt-5 grid grid-cols-2 gap-2.5">
            <DialogClose asChild>
              <Button variant="ghost">取消</Button>
            </DialogClose>
            <Button type="submit" disabled={save.isPending}>
              {save.isPending ? '保存中…' : '保存'}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  )
}
