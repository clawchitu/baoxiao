/** 退出登录：Dialog 再确认一次（设计稿「我的」屏注释） */
import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useLogout } from '@/api/account'
import { Button } from '@/components/ui/button'
import { Dialog, DialogClose, DialogContent, DialogDescription, DialogFooter, DialogTitle, DialogTrigger } from '@/components/ui/dialog'
import { Icon } from '@/components/Icons'

export function LogoutButton({ className, big = false }: { className?: string; big?: boolean }) {
  const [open, setOpen] = useState(false)
  const logout = useLogout()
  const navigate = useNavigate()
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        {big ? (
          <Button variant="danger" block className={className}>
            <Icon name="out" size={18} />
            退出登录
          </Button>
        ) : (
          <button type="button" className={className}>
            退出
          </button>
        )}
      </DialogTrigger>
      <DialogContent>
        <DialogTitle>退出登录？</DialogTitle>
        <DialogDescription>退出后要重新输入手机号和密码。</DialogDescription>
        <DialogFooter>
          <DialogClose asChild>
            <Button variant="ghost">取消</Button>
          </DialogClose>
          <Button
            variant="destructive"
            disabled={logout.isPending}
            onClick={() =>
              logout.mutate(undefined, {
                // 失败（断网）时留在原地，全局提示会说原因；Cookie 没删掉就不能装作已退出
                onSuccess: () => navigate('/login', { replace: true }),
              })
            }
          >
            退出登录
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
