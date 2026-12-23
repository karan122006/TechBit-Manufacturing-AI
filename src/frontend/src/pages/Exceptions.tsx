import { useEffect, useState } from 'react'
import { api } from '../api'
import { ExceptionItem, Invoice, User, fmtMoney } from '../types'
import { PageKey } from '../Layout'

interface ExceptionsProps {
  user: User
  filter?: string
  onNavigate: (page: PageKey, filter?: string) => void
}

export default function Exceptions({ user, filter, onNavigate }: ExceptionsProps) {
  const [exceptions, setExceptions] = useState<ExceptionItem[]>([])
  const [invoices, setInvoices] = useState<Invoice[]>([])
  const [showAll, setShowAll] = useState(filter !== 'open')
  const [searchText, setSearchText] = useState('')
  const [error, setError] = useState('')
  const [msg, setMsg] = useState('')

  useEffect(() => {
    setShowAll(filter !== 'open')
  }, [filter])

  useEffect(() => {
    loadData()
  }, [showAll])

  async function loadData() {
    try {
      const qs = showAll ? '' : '?status=open'
      const [exList, invList] = await Promise.all([
        api.get<ExceptionItem[]>(`/exceptions${qs}`),
        api.get<Invoice[]>('/invoices'),
      ])
      setExceptions(exList)
      setInvoices(invList)
    } catch (e: any) {
      setError(e.message)
    }
  }

  async function handleAction(exc: ExceptionItem, action: string, comment?: string) {
    setError('')
    setMsg('')
    try {
      const params = new URLSearchParams()
      params.append('action', action)
      if (comment) params.append('comment', comment)
      await api.post(`/exceptions/${exc.id}/actions?${params.toString()}`, {})
      setMsg(`Exception action '${action}' recorded.`)
      await loadData()
    } catch (e: any) {
      setError(e.message)
    }
  }

  function handleNotDuplicate(exc: ExceptionItem) {
    const c = window.prompt('Comment is required to mark this as NOT a duplicate (controller/admin only):')
    if (c && c.trim()) {
      handleAction(exc, 'not_duplicate', c.trim())
    } else if (c !== null) {
      setError('A non-empty comment is required to mark as not a duplicate.')
    }
  }

  const visible = exceptions.filter((e) => {
    if (!searchText.trim()) return true
    const q = searchText.toLowerCase()
    return e.type.toLowerCase().includes(q) || (e.reason || '').toLowerCase().includes(q)
  })

  return (
    <div className="space-y-4">
      {error && <div className="p-3 bg-red-50 text-red-700 rounded text-sm border border-red-200">{error}</div>}
      {msg && <div className="p-3 bg-blue-50 text-blue-800 rounded text-sm border border-blue-200">{msg}</div>}

      <div className="flex flex-wrap gap-2 items-center justify-between">
        <div className="flex gap-2 items-center">
          <button onClick={() => setShowAll(false)} className={`text-xs px-3 py-1.5 rounded ${!showAll ? 'bg-slate-800 text-white' : 'bg-white border'}`}>Open Only</button>
          <button onClick={() => setShowAll(true)} className={`text-xs px-3 py-1.5 rounded ${showAll ? 'bg-slate-800 text-white' : 'bg-white border'}`}>All Exceptions</button>
        </div>
        <input
          type="text"
          value={searchText}
          onChange={(e) => setSearchText(e.target.value)}
          placeholder="Filter by type or reason (e.g. impersonation, bank)..."
          className="text-xs border border-slate-300 rounded px-3 py-1.5 w-72"
        />
      </div>

      <div className="bg-white rounded-lg border border-slate-200 overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="bg-slate-50 text-slate-600 text-xs">
            <tr>
              <th className="text-left px-4 py-3 font-medium">Type</th>
              <th className="text-left px-4 py-3 font-medium">Invoice</th>
              <th className="text-left px-4 py-3 font-medium">Amount at Risk</th>
              <th className="text-left px-4 py-3 font-medium">Reason &amp; Recommended Action</th>
              <th className="text-left px-4 py-3 font-medium">Status / Role</th>
              <th className="text-left px-4 py-3 font-medium">Actions</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-200">
            {visible.length === 0 ? (
              <tr><td colSpan={6} className="px-4 py-8 text-center text-slate-500">No exceptions match this view.</td></tr>
            ) : (
              visible.map((exc) => {
                const isSupplierExc = ['unknown_supplier', 'supplier_mismatch', 'bank_detail_change'].includes(exc.type)
                return (
                  <tr key={exc.id} className="hover:bg-slate-50 align-top">
                    <td className="px-4 py-3">
                      <span className={`inline-block font-semibold text-xs px-2 py-1 rounded ${isSupplierExc ? 'bg-red-100 text-red-800 border border-red-300' : 'bg-slate-100 text-slate-800'}`}>
                        {exc.type.replace(/_/g, ' ')}
                      </span>
                    </td>
                    <td className="px-4 py-3 text-slate-600 whitespace-nowrap">
                      {invoices.find((i) => i.id === exc.invoice_id)?.invoice_number || exc.invoice_id.slice(0, 8)}
                    </td>
                    <td className="px-4 py-3 text-red-600 font-semibold whitespace-nowrap">{fmtMoney(exc.amount_at_risk)}</td>
                    <td className="px-4 py-3 max-w-md">
                      <p className="text-sm font-medium text-slate-900 whitespace-pre-wrap">{exc.reason}</p>
                      {exc.recommended_resolution && (
                        <p className="mt-1 text-xs text-slate-500">Recommended: {exc.recommended_resolution}</p>
                      )}
                    </td>
                    <td className="px-4 py-3 whitespace-nowrap">
                      <span className={`inline-block px-2 py-0.5 rounded text-xs ${exc.status === 'open' || exc.status === 'escalated' ? 'bg-red-100 text-red-800' : 'bg-green-100 text-green-800'}`}>
                        {exc.status}
                      </span>
                      {exc.assigned_role && (
                        <div className={`mt-1 text-[11px] font-medium ${exc.assigned_role === 'controller' ? 'text-blue-700' : 'text-slate-500'}`}>
                          Role: {exc.assigned_role}
                        </div>
                      )}
                    </td>
                    <td className="px-4 py-3 space-x-1.5 whitespace-nowrap">
                      {exc.status !== 'resolved' && exc.status !== 'rejected' && (
                        exc.type === 'duplicate_invoice' ? (
                          <>
                            <button onClick={() => handleNotDuplicate(exc)} className="text-xs bg-green-600 text-white px-2 py-1 rounded hover:bg-green-700">Not a duplicate</button>
                            <button onClick={() => handleAction(exc, 'reject')} className="text-xs bg-red-600 text-white px-2 py-1 rounded hover:bg-red-700">Reject invoice</button>
                            <button onClick={() => handleAction(exc, 'escalate')} className="text-xs bg-slate-600 text-white px-2 py-1 rounded hover:bg-slate-700">Escalate</button>
                          </>
                        ) : (
                          <>
                            <button onClick={() => handleAction(exc, 'approve')} className="text-xs bg-green-600 text-white px-2 py-1 rounded hover:bg-green-700">Approve</button>
                            <button onClick={() => handleAction(exc, 'reject')} className="text-xs bg-red-600 text-white px-2 py-1 rounded hover:bg-red-700">Reject</button>
                            <button onClick={() => handleAction(exc, 'escalate')} className="text-xs bg-slate-600 text-white px-2 py-1 rounded hover:bg-slate-700">Escalate</button>
                          </>
                        )
                      )}
                    </td>
                  </tr>
                )
              })
            )}
          </tbody>
        </table>
      </div>
    </div>
  )
}
