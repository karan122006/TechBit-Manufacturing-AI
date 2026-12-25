import { useEffect, useState } from 'react'
import { api } from '../api'
import { fmtMoney } from '../types'
import { PageKey } from '../Layout'

// GET /dashboard/overview (backend: services/dashboard_overview.py)
interface QueueItem { id: string; number: string; supplier: string; total: string; currency: string; status: string; reason: string; at_risk: string; due_date: string | null }
interface Overview {
  needs_decision: { count: number; amount: string; at_risk: string; items: QueueItem[] }
  ready_to_approve: { count: number; amount: string; items: QueueItem[] }
  approved_to_pay: { count: number; amount: string }
  protected: { total: string; held_back: string; rejected: string; under_review: string }
  caught: { label: string; count: number }[]
  clean_rate: { cleared: number; of: number; pct: number | null }
  payments: { overdue_count: number; overdue_amount: string; due_7_count: number; due_7_amount: string }
  invoices_total: number
}

interface DashboardProps {
  onNavigate: (page: PageKey, filter?: string) => void
  onOpenReview?: (invoiceId: string) => void
}

const STATUS_LABEL: Record<string, string> = {
  exception: 'Problem found', extraction_review: 'Values to confirm', received: 'Not checked yet',
  matching: 'Checking', processing: 'Checking', awaiting_approval: 'Ready to approve',
}

export default function Dashboard({ onNavigate, onOpenReview }: DashboardProps) {
  const [o, setO] = useState<Overview | null>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    api.get<Overview>('/dashboard/overview').then(setO).catch((e: any) => setError(e.message))
  }, [])

  if (error) return <div className="p-4 bg-red-50 text-red-700 rounded border border-red-200 text-sm">{error}</div>
  if (!o) {
    return (
      <div role="status" className="flex items-center gap-2 text-slate-600 text-sm">
        <span className="inline-block h-4 w-4 rounded-full border-2 border-slate-300 border-t-slate-700 animate-spin" />Loading your payables…
      </div>
    )
  }

  const open = (id: string) => (onOpenReview ? onOpenReview(id) : onNavigate('review'))
  const maxCaught = Math.max(1, ...o.caught.map((c) => c.count))

  const tiles = [
    { label: 'Needs your decision', value: String(o.needs_decision.count), sub: `${fmtMoney(o.needs_decision.at_risk)} at risk`, tone: 'text-amber-800', go: () => onNavigate('exceptions', 'open') },
    { label: 'Ready to approve', value: String(o.ready_to_approve.count), sub: `${fmtMoney(o.ready_to_approve.amount)} checked and clean`, tone: 'text-slate-900', go: () => onNavigate('invoices', 'awaiting_approval') },
    { label: 'Approved to pay', value: fmtMoney(o.approved_to_pay.amount), sub: `${o.approved_to_pay.count} invoice${o.approved_to_pay.count === 1 ? '' : 's'} · ${o.payments.due_7_count} due in 7 days`, tone: 'text-emerald-700', go: () => onNavigate('invoices', 'approved') },
    { label: 'Money protected', value: fmtMoney(o.protected.total), sub: `${fmtMoney(o.protected.held_back)} held back · ${fmtMoney(o.protected.rejected)} rejected`, tone: 'text-emerald-700', go: () => onNavigate('exceptions', 'all') },
  ]

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-4">
        {tiles.map((t) => (
          <button key={t.label} onClick={t.go} className="text-left bg-white rounded-xl border border-slate-200 p-5 hover:border-blue-400 hover:shadow-sm transition">
            <div className="text-xs font-semibold uppercase tracking-wider text-slate-600">{t.label}</div>
            <div className={`text-2xl font-bold mt-2 tabular-nums ${t.tone}`}>{t.value}</div>
            <div className="text-sm text-slate-600 mt-1">{t.sub}</div>
          </button>
        ))}
      </div>

      <div className="flex flex-wrap gap-6 items-start">
        <section className="flex-[999_1_560px] min-w-0 bg-white rounded-xl border border-slate-200">
          <div className="px-5 pt-5 pb-3 flex flex-wrap items-baseline justify-between gap-2">
            <h2 className="text-base font-semibold text-slate-900">Needs your decision</h2>
            <span className="text-sm text-slate-600">Biggest risk first · open one to see what to pay</span>
          </div>
          {o.needs_decision.items.length === 0 ? (
            <p className="px-5 pb-5 text-sm text-slate-600">Nothing waiting. Every invoice is either clean or decided.</p>
          ) : (
            <ul className="divide-y divide-slate-100">
              {o.needs_decision.items.map((i) => (
                <li key={i.id}>
                  <button onClick={() => open(i.id)} className="w-full text-left px-5 py-3.5 hover:bg-slate-50 flex flex-wrap gap-x-4 gap-y-1 items-center">
                    <div className="flex-1 min-w-[220px]">
                      <div className="font-semibold text-slate-900">{i.number} · {i.supplier}</div>
                      <div className="text-sm text-slate-600 truncate">{i.reason}</div>
                    </div>
                    <span className="text-xs font-semibold px-2.5 py-1 rounded-full bg-amber-50 text-amber-800">{STATUS_LABEL[i.status] || i.status}</span>
                    <div className="text-right tabular-nums w-[150px]">
                      <div className="font-semibold text-slate-900">{fmtMoney(i.total)}</div>
                      {Number(i.at_risk) > 0 && <div className="text-xs text-amber-800">{fmtMoney(i.at_risk)} at risk</div>}
                    </div>
                  </button>
                </li>
              ))}
            </ul>
          )}
          {o.needs_decision.count > o.needs_decision.items.length && (
            <div className="px-5 py-3 border-t border-slate-100">
              <button onClick={() => onNavigate('exceptions', 'open')} className="text-sm text-blue-700 hover:underline">See all {o.needs_decision.count}</button>
            </div>
          )}
        </section>

        <div className="flex-[1_1_320px] min-w-0 space-y-6">
          <section className="bg-white rounded-xl border border-slate-200 p-5 space-y-3">
            <h2 className="text-base font-semibold text-slate-900">Problems caught before payment</h2>
            {o.caught.length === 0 && <p className="text-sm text-slate-600">None yet.</p>}
            <ul className="space-y-2.5">
              {o.caught.map((c) => (
                <li key={c.label} className="text-sm">
                  <div className="flex justify-between gap-3"><span className="text-slate-800">{c.label}</span><b className="tabular-nums">{c.count}</b></div>
                  <div className="mt-1 h-1.5 rounded-full bg-slate-100" aria-hidden="true"><div className="h-1.5 rounded-full bg-blue-600" style={{ width: `${(c.count / maxCaught) * 100}%` }} /></div>
                </li>
              ))}
            </ul>
          </section>

          <section className="bg-white rounded-xl border border-slate-200 p-5 space-y-2">
            <h2 className="text-base font-semibold text-slate-900">Cleared with no problems</h2>
            <div className="text-3xl font-bold tabular-nums text-slate-900">{o.clean_rate.pct == null ? '—' : `${o.clean_rate.pct}%`}</div>
            <p className="text-sm text-slate-600">{o.clean_rate.cleared} of {o.clean_rate.of} invoices that reached approval needed no exception. Higher means less checking for your team.</p>
          </section>
        </div>
      </div>

      <div className="flex flex-wrap gap-6 items-start">
        <section className="flex-[999_1_560px] min-w-0 bg-white rounded-xl border border-slate-200">
          <div className="px-5 pt-5 pb-3 flex flex-wrap items-baseline justify-between gap-2">
            <h2 className="text-base font-semibold text-slate-900">Ready to approve</h2>
            <span className="text-sm text-slate-600">All checks passed · soonest due first</span>
          </div>
          {o.ready_to_approve.items.length === 0 ? (
            <p className="px-5 pb-5 text-sm text-slate-600">No clean invoices waiting.</p>
          ) : (
            <ul className="divide-y divide-slate-100">
              {o.ready_to_approve.items.map((i) => (
                <li key={i.id}>
                  <button onClick={() => open(i.id)} className="w-full text-left px-5 py-3 hover:bg-slate-50 flex flex-wrap gap-4 items-center">
                    <div className="flex-1 min-w-[220px]"><div className="font-semibold text-slate-900">{i.number} · {i.supplier}</div><div className="text-sm text-slate-600">{i.due_date ? `Due ${i.due_date}` : 'No due date'}</div></div>
                    <div className="font-semibold tabular-nums text-emerald-700">{fmtMoney(i.total)}</div>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="flex-[1_1_320px] min-w-0 bg-white rounded-xl border border-slate-200 p-5 space-y-3">
          <h2 className="text-base font-semibold text-slate-900">Payments</h2>
          <button onClick={() => onNavigate('invoices', 'overdue')} className="w-full flex justify-between gap-3 text-sm hover:underline">
            <span className="text-slate-700">Overdue · {o.payments.overdue_count}</span><b className={Number(o.payments.overdue_amount) > 0 ? 'text-red-700' : ''}>{fmtMoney(o.payments.overdue_amount)}</b>
          </button>
          <button onClick={() => onNavigate('invoices', 'due_7')} className="w-full flex justify-between gap-3 text-sm hover:underline">
            <span className="text-slate-700">Due in 7 days · {o.payments.due_7_count}</span><b>{fmtMoney(o.payments.due_7_amount)}</b>
          </button>
          <div className="flex justify-between gap-3 text-sm"><span className="text-slate-700">Under review</span><b className="text-amber-800">{fmtMoney(o.protected.under_review)}</b></div>
          <p className="text-xs text-slate-600 pt-1">Nothing is ever paid without a person approving it.</p>
        </section>
      </div>
    </div>
  )
}
