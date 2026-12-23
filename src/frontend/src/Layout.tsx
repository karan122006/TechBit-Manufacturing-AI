import { ReactNode } from 'react'
import { User } from './types'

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

const NAV_ITEMS: { key: PageKey; label: string }[] = [
  { key: 'dashboard', label: 'Dashboard' },
  { key: 'suppliers', label: 'Suppliers' },
  { key: 'purchase-orders', label: 'Purchase Orders' },
  { key: 'goods-receipts', label: 'Goods Receipts' },
  { key: 'invoices', label: 'Invoices' },
  { key: 'review', label: 'Review' },
  { key: 'matching', label: 'Matching' },
  { key: 'exceptions', label: 'Exceptions' },
  { key: 'payments', label: 'Payments' },
  { key: 'integrations', label: 'Integrations' },
]

interface LayoutProps {
  currentPage: PageKey
  onNavigate: (page: PageKey) => void
  onLogout: () => void
  user: User | null
  children: ReactNode
}

export default function Layout({
  currentPage,
  onNavigate,
  onLogout,
  user,
  children,
}: LayoutProps) {
  return (
    <div className="min-h-screen flex bg-slate-50">
      {/* Sidebar */}
      <aside className="w-60 bg-white border-r border-slate-200 flex flex-col">
        <div className="px-5 py-4 border-b border-slate-200">
          <div className="text-lg font-bold text-slate-900">TechBit</div>
          <div className="text-xs text-slate-500">Manufacturing Finance AI</div>
        </div>
        <nav className="flex-1 py-3">
          {NAV_ITEMS.map((item) => (
            <button
              key={item.key}
              onClick={() => onNavigate(item.key)}
              className={`w-full text-left px-5 py-2.5 text-sm font-medium transition ${
                currentPage === item.key
                  ? 'bg-blue-50 text-blue-700 border-r-2 border-blue-600'
                  : 'text-slate-600 hover:bg-slate-100'
              }`}
            >
              {item.label}
            </button>
          ))}
        </nav>
        <div className="p-4 border-t border-slate-200">
          <div className="text-xs text-slate-500">Signed in as</div>
          <div className="text-sm font-medium text-slate-800 truncate">
            {user?.full_name || user?.email || 'User'}
          </div>
          <div className="text-xs text-slate-500 mb-3">{user?.role}</div>
          <button
            onClick={onLogout}
            className="w-full text-sm text-red-600 hover:text-red-700 border border-red-200 rounded px-3 py-1.5 hover:bg-red-50"
          >
            Logout
          </button>
        </div>
      </aside>

      {/* Main content */}
      <main className="flex-1 flex flex-col min-w-0">
        <header className="bg-white border-b border-slate-200 px-6 py-4">
          <h1 className="text-lg font-semibold text-slate-800 capitalize">
            {NAV_ITEMS.find((n) => n.key === currentPage)?.label || currentPage}
          </h1>
        </header>
        <div className="flex-1 p-6 overflow-auto">{children}</div>
      </main>
    </div>
  )
}
