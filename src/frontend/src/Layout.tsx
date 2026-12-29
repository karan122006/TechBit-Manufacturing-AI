import { ReactNode, useCallback, useEffect, useRef, useState } from 'react'
import { toast } from 'sonner'
import { api } from './api'
import { User, initials } from './types'
import Icon, { Wordmark } from './Icon'
import SubscriptionBanner from './components/SubscriptionBanner'
import { Avatar, AvatarFallback } from '@/components/ui/avatar'
import { Button } from '@/components/ui/button'

export type PageKey =
  | 'dashboard'
  | 'suppliers'
  | 'purchase-orders'
  | 'goods-receipts'
  | 'invoices'
  | 'review'
  | 'matching'
  | 'exceptions'
  | 'payments'
  | 'integrations'
  | 'team'
  | 'profile'

interface NavItem { key: PageKey; label: string; icon: string; title: string; subtitle: string }

// Grouped by the job a person is doing, most frequent first.
const NAV_GROUPS: { label: string; items: NavItem[] }[] = [
  {
    label: 'Work',
    items: [
      { key: 'dashboard', label: 'Overview', icon: 'home', title: 'Overview', subtitle: 'What needs you today, and what Eunomic caught' },
      { key: 'review', label: 'Review & approve', icon: 'review', title: 'Review & approve', subtitle: 'What the invoice claims, what we know, what we pay' },
      { key: 'exceptions', label: 'Exceptions', icon: 'alert', title: 'Exceptions', subtitle: 'Problems found before payment, each with the money at risk' },
      { key: 'payments', label: 'Payments', icon: 'wallet', title: 'Payments', subtitle: 'Approved amounts, due dates and recorded payments' },
    ],
  },
  {
    label: 'Records',
    items: [
      { key: 'invoices', label: 'Invoices', icon: 'doc', title: 'Invoices', subtitle: 'Every supplier invoice and where it stands' },
      { key: 'purchase-orders', label: 'Purchase orders', icon: 'cart', title: 'Purchase orders', subtitle: 'What you ordered, at what price' },
      { key: 'goods-receipts', label: 'Goods receipts', icon: 'truck', title: 'Goods receipts', subtitle: 'What arrived and what passed inspection' },
      { key: 'suppliers', label: 'Suppliers', icon: 'building', title: 'Suppliers', subtitle: 'Verified supplier details, tax IDs and bank accounts' },
    ],
  },
  {
    label: 'Setup',
    items: [
      { key: 'matching', label: 'Matching', icon: 'scale', title: 'Matching', subtitle: 'Compare an invoice with its PO and goods receipt' },
      { key: 'integrations', label: 'Integrations', icon: 'plug', title: 'Integrations', subtitle: 'Email, imports, exports and upkeep' },
      { key: 'team', label: 'Team', icon: 'users', title: 'Team', subtitle: 'Who can sign in, their roles and your company details' },
    ],
  },
]
const ALL_ITEMS: NavItem[] = [
  ...NAV_GROUPS.flatMap((g) => g.items),
  { key: 'profile', label: 'Your profile', icon: 'users', title: 'Your profile', subtitle: 'Your details, your business and your team' },
]

interface LayoutProps {
  currentPage: PageKey
  onNavigate: (page: PageKey, filter?: string) => void
  onLogout: () => void
  user: User | null
  children: ReactNode
}

export default function Layout({ currentPage, onNavigate, onLogout, user, children }: LayoutProps) {
  const page = ALL_ITEMS.find((n) => n.key === currentPage)
  const name = user?.full_name || user?.email || 'User'
  const [todo, setTodo] = useState<Record<string, { count: number; text: string }>>({})

  // Keep the last counts if one refresh fails
  const refreshTodo = useCallback(() => { api.get('/dashboard/notifications').then(setTodo).catch(() => {}) }, [])
  useEffect(() => { refreshTodo() }, [currentPage, refreshTodo])
  useEffect(() => {
    window.addEventListener('eunomic:changed', refreshTodo)
    const timer = setInterval(refreshTodo, 60_000)
    return () => { window.removeEventListener('eunomic:changed', refreshTodo); clearInterval(timer) }
  }, [refreshTodo])

  // Tell people once per sign-in that something was handed to them
  const told = useRef(false)
  useEffect(() => {
    if (told.current || !todo.mine) return
    told.current = true
    toast.warning(`${todo.mine.count} problem${todo.mine.count === 1 ? '' : 's'} escalated to you`, { duration: 12_000, icon: <Icon name="send" size={22} fill />, action: { label: 'View', onClick: () => onNavigate('exceptions', 'mine') } })
  }, [todo, onNavigate])

  return (
    <div className="min-h-screen md:flex bg-brand-pale">
      <aside className="w-full md:w-60 md:shrink-0 md:h-screen md:sticky md:top-0 border-b border-slate-200 bg-white text-slate-600 md:border-b-0 md:border-r flex flex-col">
        <div className="px-4 h-16 flex flex-col justify-center gap-1">
          <Wordmark height={22} />
          <div className="text-xs text-slate-500 pl-0.5">Finance operations</div>
        </div>

        <nav aria-label="Main" className="flex-1 overflow-y-auto px-3 pb-3 flex md:flex-col gap-0.5 md:gap-4 overflow-x-auto [scrollbar-color:theme(colors.slate.300)_transparent] [scrollbar-width:thin]">
          {NAV_GROUPS.map((g) => (
            <div key={g.label} className="flex md:flex-col gap-0.5 md:min-w-0">
              <div className="hidden md:block px-2.5 pb-1 text-xs text-slate-500">{g.label}</div>
              {g.items.map((item) => {
                const active = currentPage === item.key
                const n = todo[item.key]
                return (
                  <button
                    key={item.key}
                    onClick={() => onNavigate(item.key)}
                    aria-current={active ? 'page' : undefined}
                    title={n && `${n.count} ${n.text}`}
                    className={`flex items-center gap-2.5 whitespace-nowrap rounded-lg px-2.5 min-h-[38px] text-sm font-medium ${
                      active ? 'bg-brand-mint/35 text-brand-navy' : 'hover:bg-brand-pale hover:text-brand-navy'
                    }`}
                  >
                    <Icon name={item.icon} size={20} fill={active} className={active ? 'text-brand-green' : ''} />
                    {item.label}
                    {n && <span aria-hidden="true" className="ml-auto grid h-5 min-w-5 place-items-center rounded-full bg-red-600 px-1.5 text-[11px] font-semibold leading-none tabular-nums text-white">{n.count > 99 ? '99+' : n.count}</span>}
                  </button>
                )
              })}
            </div>
          ))}
        </nav>

        <div className="hidden md:flex items-center gap-2.5 px-3 py-3 border-t border-slate-200">
          <button onClick={() => onNavigate('profile')} title="Your profile" aria-current={currentPage === 'profile' ? 'page' : undefined}
            className="flex min-w-0 flex-1 items-center gap-2.5 rounded-lg p-1.5 text-left leading-tight hover:bg-brand-pale aria-[current=page]:bg-brand-mint/35">
            <Avatar className="h-8 w-8"><AvatarFallback className="bg-brand-mint text-xs font-semibold text-brand-navy">{initials(name)}</AvatarFallback></Avatar>
            <span className="min-w-0">
              <span className="block truncate text-sm font-medium text-brand-navy">{name}</span>
              <span className="block text-xs capitalize text-slate-500">{user?.role}</span>
            </span>
          </button>
          <button onClick={onLogout} aria-label="Sign out" title="Sign out" className="h-9 w-9 grid place-items-center rounded-lg hover:bg-brand-pale hover:text-brand-navy">
            <Icon name="logout" />
          </button>
        </div>
      </aside>

      <main className="flex-1 min-w-0">
        <div className="mx-auto max-w-[1400px] px-5 md:px-8 py-6 md:py-8">
          <header className="mb-6 flex flex-wrap items-end justify-between gap-3">
            <div>
              <h1 className="text-[22px] font-semibold tracking-tight text-slate-900">{page?.title || currentPage}</h1>
              {page?.subtitle && <p className="mt-1 text-sm text-slate-500">{page.subtitle}</p>}
            </div>
            <div className="flex gap-1 md:hidden">
              <Button variant="ghost" onClick={() => onNavigate('profile')}>Profile</Button>
              <Button variant="ghost" onClick={onLogout}>Sign out</Button>
            </div>
          </header>
          <SubscriptionBanner />
          {children}
        </div>
      </main>
    </div>
  )
}
