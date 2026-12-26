import { FormEvent, useEffect, useState } from 'react'
import { rowState } from '../useApi'
import { api } from '../api'
import { Invoice, Payment } from '../types'

export default function Payments() {
  const [payments, setPayments] = useState<Payment[]>([])
  const [invoices, setInvoices] = useState<Invoice[]>([])
  const [selectedInvoiceId, setSelectedInvoiceId] = useState('')
  const [amount, setAmount] = useState('')
  const [reference, setReference] = useState('')
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    loadData()
  }, [])

  async function loadData() {
    setLoading(true)
    try {
      const [payList, invList] = await Promise.all([
        api.get<Payment[]>('/payments'),
        api.get<Invoice[]>('/invoices'),
      ])
      setPayments(payList)
      setInvoices(invList)
      const payable = invList.filter(
        (i) => i.status === 'approved' || i.status === 'partially_paid',
      )
      if (payable.length && !selectedInvoiceId) {
        setSelectedInvoiceId(payable[0].id)
        setAmount(String(payable[0].total || 0))
      }
    } catch (e: any) {
      setError(e.message)
    } finally {
      setLoading(false)
    }
  }

  async function handleRecord(e: FormEvent) {
    e.preventDefault()
    setError('')
    try {
      const params = new URLSearchParams()
      params.append('invoice_id', selectedInvoiceId)
      params.append('amount', amount)
      if (reference) params.append('reference', reference)
      await api.post(`/payments?${params.toString()}`, {})
      setReference('')
      await loadData()
    } catch (e: any) {
      setError(e.message)
    }
  }

  const payableInvoices = invoices.filter(
    (i) => i.status === 'approved' || i.status === 'partially_paid',
  )

  return (
    <div className="space-y-6">
      {error && (
        <div className="p-3 bg-red-50 text-red-700 rounded-lg text-sm">{error}</div>
      )}

      <div className="card p-5">
        <h2 className="text-[15px] font-semibold text-slate-900 mb-2">
          Record a payment
        </h2>
        <p className="text-xs text-slate-500 mb-4">
          Records a payment against an approved invoice. Does not move money.
        </p>
        <form onSubmit={handleRecord} className="grid grid-cols-1 md:grid-cols-4 gap-3">
          <select
            value={selectedInvoiceId}
            onChange={(e) => {
              setSelectedInvoiceId(e.target.value)
              const inv = invoices.find((i) => i.id === e.target.value)
              if (inv) setAmount(String(inv.total || 0))
            }}
            required
            className="border border-slate-300 rounded-lg px-3 py-2 text-sm"
          >
            <option value="">Select approved invoice...</option>
            {payableInvoices.map((inv) => (
              <option key={inv.id} value={inv.id}>
                {inv.invoice_number} — RM {inv.total}
              </option>
            ))}
          </select>
          <input
            type="number"
            step="0.01"
            placeholder="Amount (RM)"
            value={amount}
            onChange={(e) => setAmount(e.target.value)}
            required
            className="border border-slate-300 rounded-lg px-3 py-2 text-sm"
          />
          <input
            placeholder="Reference (e.g. TT-001)"
            value={reference}
            onChange={(e) => setReference(e.target.value)}
            className="border border-slate-300 rounded-lg px-3 py-2 text-sm"
          />
          <button
            type="submit"
            disabled={!selectedInvoiceId}
            className="bg-slate-900 text-white rounded-lg px-4 py-2 text-sm hover:bg-slate-800 disabled:opacity-50"
          >
            Record payment
          </button>
        </form>
      </div>

      <div className="card overflow-hidden">
        <table className="w-full text-sm">
          <thead className="bg-slate-50 text-slate-600">
            <tr>
              <th className="text-left px-4 py-3 font-medium">Invoice</th>
              <th className="text-left px-4 py-3 font-medium">Amount</th>
              <th className="text-left px-4 py-3 font-medium">Date</th>
              <th className="text-left px-4 py-3 font-medium">Reference</th>
              <th className="text-left px-4 py-3 font-medium">Status</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-200">
            {rowState(loading, '', payments.length === 0, 'No payments recorded yet.') ? (
              <tr>
                <td colSpan={5} role="status" className="px-4 py-6 text-center text-slate-500">
                  {rowState(loading, '', payments.length === 0, 'No payments recorded yet.')}
                </td>
              </tr>
            ) : (
              payments.map((p) => (
                <tr key={p.id} className="hover:bg-slate-50">
                  <td className="px-4 py-3 font-medium text-slate-800">
                    {invoices.find((i) => i.id === p.invoice_id)?.invoice_number ||
                      p.invoice_id.slice(0, 8)}
                  </td>
                  <td className="px-4 py-3 text-slate-600">
                    RM {p.amount.toLocaleString()}
                  </td>
                  <td className="px-4 py-3 text-slate-600">{p.payment_date}</td>
                  <td className="px-4 py-3 text-slate-600">
                    {p.reference || '-'}
                  </td>
                  <td className="px-4 py-3">
                    <span className="inline-block px-2 py-0.5 rounded-lg text-xs bg-emerald-50 text-emerald-800">
                      {p.status}
                    </span>
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </div>
  )
}
