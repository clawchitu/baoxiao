import { zodResolver } from '@hookform/resolvers/zod'
import { useState } from 'react'
import { useForm } from 'react-hook-form'
import { Link } from 'react-router-dom'
import { toast } from 'sonner'
import { useChangePassword, useSaveHeader, type Me } from '@/api/account'
import { errorMessage, isApiError } from '@/api/client'
import { Footer } from '@/components/Footer'
import { Icon } from '@/components/Icons'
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
            <MenuItem icon="key" title="修改密码" onClick={() => setPwOpen(true)} />
            {me.is_admin && <MenuItem icon="team" title="成员管理" sub="仅管理员可见 · 建号、停用、重置密码" to="/admin/users" />}
          </Card>
          <LogoutButton big />
          <Footer />
        </div>
      </div>
      <ChangePasswordDialog open={pwOpen} onOpenChange={setPwOpen} />
    </>
  )
}

function MenuItem({ icon, title, sub, to, onClick }: { icon: 'key' | 'team'; title: string; sub?: string; to?: string; onClick?: () => void }) {
  const body = (
    <>
      <span className="flex size-[42px] flex-none items-center justify-center rounded-[10px] bg-[#f1f2f4] text-[#4b5563]">
        <Icon name={icon} />
      </span>
      <span className="min-w-0 flex-1 text-left">
        <b className="block text-base">{title}</b>
        {sub && <span className="text-[13.5px] text-muted-foreground">{sub}</span>}
      </span>
      <Icon name="chev" size={18} className="text-[#a1a1aa]" />
    </>
  )
  const cls = 'flex min-h-[60px] w-full items-center gap-3 border-t border-[#f0f1f3] py-3 first:border-t-0'
  return to ? (
    <Link to={to} className={cls}>
      {body}
    </Link>
  ) : (
    <button type="button" className={cls} onClick={onClick}>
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
