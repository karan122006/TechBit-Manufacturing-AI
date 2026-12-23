import { useEffect, useState } from 'react'
import { api } from '../api'
import { DashboardKPIs, fmtMoney } from '../types'
import { PageKey } from '../Layout'

interface DashboardProps {
  onNavigate: (page: PageKey, filter?: string) => void
}

export default function Dashboard({ onNavigate }: DashboardProps) {
  const [kpis, setKpis] = useState<DashboardKPIs | null>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    api.get<DashboardKPIs>('/dashboard/kpis').then(setKpis).catch((e: any) => setError(e.message))
  }, [])

  if (error) {
    return <div className="p-4 bg-red-50 text-red-700 rounded border border-red-200 text-sm">{error}</div>
  }
  if (!kpis) {
    return <div className="text-slate-500 text-sm">Loading dashboard...</div>
  }

  const cards: { label: string; value: string; sub: string; color: string; onClick: () => void }[] = [
    {
      label: 'Total Accounts Payable',
      value: fmtMoney(kpis.total_ap),
      sub: 'Unpaid supplier invoices — click to view',
      color: 'text-slate-900',
      onClick: () => onNavigate('invoices', 'payables'),
    },
    {
      label: 'Overdue Payments',
      value: fmtMoney(kpis.overdue_amount || 0),
      sub: `${kpis.overdue_invoices} invoices overdue — click to view`,
      color: 'text-red-600',
      onClick: () => onNavigate('invoices', 'overdue'),
    },
    {
      label: 'Due in Next 7 Days',
      value: fmtMoney(kpis.due_in_7_days || kpis.upcoming_obligations || 0),
      sub: `${kpis.due_in_7_count || 0} invoices due within 7 days`,
      color: 'text-amber-600',
      onClick: () => onNavigate('invoices', 'due_7'),
    },
    {
      label: 'Due in Next 30 Days',
      value: fmtMoney(kpis.due_in_30_days || 0),
      sub: `${kpis.due_in_30_count || 0} invoices due within 30 days`,
      color: 'text-blue-700',
      onClick: () => onNavigate('invoices', 'due_30'),
    },
    {
      label: 'Open Exceptions',
      value: String(kpis.open_exceptions),
      sub: 'Needs human decision — click to review',
      color: 'text-red-600',
      onClick: () => onNavigate('exceptions', 'open'),
    },
    {
      label: 'Amount at Risk',
      value: fmtMoney(kpis.amount_at_risk || 0),
      sub: 'Held pending discrepancy resolution',
      color: 'text-red-600',
      onClick: () => onNavigate('exceptions', 'open'),
    },
    {
      label: 'Awaiting Approval',
      value: String(kpis.awaiting_approval_count),
      sub: 'Ready for human approval',
      color: 'text-slate-800',
      onClick: () => onNavigate('invoices', 'awaiting_approval'),
    },
    {
      label: 'Approved to Pay',
      value: fmtMoney(kpis.approved_total),
      sub: 'Ready to record payment',
      color: 'text-green-700',
      onClick: () => onNavigate('invoices', 'approved'),
    },
  ]

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        {cards.map((c) => (
          <button
            key={c.label}
            onClick={c.onClick}
            className="text-left bg-white rounded-lg border border-slate-200 p-4 shadow-sm hover:border-blue-400 hover:shadow transition cursor-pointer"
          >
            <div className="text-xs font-medium text-slate-500 mb-2">{c.label}</div>
            <div className={`text-xl font-bold ${c.color}`}>{c.value}</div>
            <div className="text-xs text-slate-400 mt-2">{c.sub}</div>
          </button>
        ))}
      </div>

      <div className="bg-white rounded-lg border border-slate-200 p-5">
        <div className="text-sm font-semibold text-slate-800">Quick Guide</div>
        <p className="text-xs text-slate-500 mt-1">
          Upload invoices (single or batch of 20) → review low-confidence fields → run match → resolve exceptions or approve → record payment. Nothing is ever auto-approved.
        </p>
      </div>
    </div>
  )
}
