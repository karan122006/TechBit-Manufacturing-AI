import { CheckCircle, HourglassMedium, Info, XCircle } from '@phosphor-icons/react'
import { Toaster as Sonner } from 'sonner'

// Notices in the top middle. The colour is the feeling of the action:
// green it went well, red it was refused or failed, amber someone still has to act, blue just so you know.
export function Toaster() {
  return (
    <Sonner
      position="top-center" closeButton duration={6000}
      icons={{
        success: <CheckCircle size={22} weight="fill" />, error: <XCircle size={22} weight="fill" />,
        warning: <HourglassMedium size={22} weight="fill" />, info: <Info size={22} weight="fill" />,
      }}
      toastOptions={{
        classNames: {
          toast: '!gap-3 !rounded-lg !border-0 !p-4 !font-sans !text-sm !shadow-xl',
          description: '!text-inherit opacity-90',
          icon: '!m-0 !h-6 !w-6',
          actionButton: '!bg-white !text-slate-900',
          closeButton: '!border-slate-200 !bg-white !text-slate-700',
          success: '!bg-emerald-700 !text-white',
          error: '!bg-red-700 !text-white',
          warning: '!bg-amber-400 !text-amber-950',
          info: '!bg-sky-700 !text-white',
        },
      }}
    />
  )
}
