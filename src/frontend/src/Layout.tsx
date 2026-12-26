import { ReactNode } from 'react'
import { User } from './types'
import Icon, { LogoMark } from './Icon'
import SubscriptionBanner from './components/SubscriptionBanner'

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

interface NavItem { key: PageKey; label: string; icon: string; title: string; subtitle: string }

// Grouped by the job a person is doing, most frequent first.
const NAV_GROUPS: { label: string; items: NavItem[] }[] = [
  {
    label: 'Work',
    items: [
      { key: 'dashboard', label: 'Overview', icon: 'home', title: 'Overview', subtitle: 'What needs you today, and what TechBit caught' },
      { key: 'review', label: 'Review & approve', icon: 'check', title: 'Review & approve', subtitle: 'What the invoice claims, what we know, what we pay' },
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
      { key: 'integrations', label: 'Integrations', icon: 'plug', title: 'Integrations', subtitle: 'Connections to accounting and e-invoicing' },
      { key: 'team', label: 'Team', icon: 'users', title: 'Team', subtitle: 'Who can sign in, their roles, and your password' },
    ],
  },
]
const ALL_ITEMS = NAV_GROUPS.flatMap((g) => g.items)

interface LayoutProps {
  currentPage: PageKey
  onNavigate: (page: PageKey) => void
  onLogout: () => void
  user: User | null
  children: ReactNode
}

export default function Layout({ currentPage, onNavigate, onLogout, user, children }: LayoutProps) {
  const page = ALL_ITEMS.find((n) => n.key === currentPage)
  const name = user?.full_name || user?.email || 'User'
  const initials = name.split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0]?.toUpperCase()).join('')

  return (
    <div className="min-h-screen flex flex-wrap md:flex-nowrap bg-slate-50">
      <aside className="w-full md:w-60 md:shrink-0 md:h-screen md:sticky md:top-0 bg-white md:border-r border-b md:border-b-0 border-slate-200 flex flex-col">
        <div className="px-4 h-16 flex items-center gap-2.5">
          <LogoMark />
          <div className="leading-tight">
            <div className="text-[15px] font-semibold tracking-tight text-slate-900">TechBit</div>
            <div className="text-[11px] text-slate-500">Finance operations</div>
          </div>
        </div>

        <nav aria-label="Main" className="flex-1 overflow-y-auto px-3 pb-3 flex md:flex-col gap-4 md:gap-5 overflow-x-auto">
          {NAV_GROUPS.map((g) => (
            <div key={g.label} className="flex md:flex-col gap-0.5 md:min-w-0">
              <div className="hidden md:block px-2.5 pb-1.5 text-[11px] font-semibold uppercase tracking-[0.08em] text-slate-500">{g.label}</div>
              {g.items.map((item) => {
                const active = currentPage === item.key
                return (
                  <button
                    key={item.key}
                    onClick={() => onNavigate(item.key)}
                    aria-current={active ? 'page' : undefined}
                    className={`flex items-center gap-2.5 whitespace-nowrap rounded-lg px-2.5 min-h-[38px] text-sm font-medium ${
                      active ? 'bg-slate-100 text-slate-900' : 'text-slate-600 hover:bg-slate-50 hover:text-slate-900'
                    }`}
                  >
                    <Icon name={item.icon} className={active ? 'text-slate-900' : 'text-slate-500'} />
                    {item.label}
                  </button>
                )
              })}
            </div>
          ))}
        </nav>

        <div className="hidden md:flex items-center gap-2.5 px-3 py-3 border-t border-slate-200">
          <div className="h-8 w-8 rounded-full bg-slate-900 text-white text-xs font-semibold grid place-items-center" aria-hidden="true">{initials || 'U'}</div>
          <div className="min-w-0 flex-1 leading-tight">
            <div className="text-sm font-medium text-slate-900 truncate">{name}</div>
            <div className="text-[11px] text-slate-500 capitalize">{user?.role}</div>
          </div>
          <button onClick={onLogout} aria-label="Sign out" title="Sign out" className="h-9 w-9 grid place-items-center rounded-lg text-slate-500 hover:bg-slate-100 hover:text-slate-900">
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
            <button onClick={onLogout} className="md:hidden btn-ghost">Sign out</button>
          </header>
          <SubscriptionBanner />
          {children}
        </div>
      </main>
    </div>
  )
}
