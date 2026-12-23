import { useEffect, useState } from 'react'
import { api } from '../api'
import { Invoice } from '../types'

export default function Matching() {
  const [invoices, setInvoices] = useState<Invoice[]>([])
  const [selectedId, setSelectedId] = useState('')
  const [result, setResult] = useState<any>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    loadInvoices()
  }, [])

  async function loadInvoices() {
    try {
      const list = await api.get<Invoice[]>('/invoices')
      setInvoices(list)
      if (list.length && !selectedId) setSelectedId(list[0].id)
    } catch (e: any) {
      setError(e.message)
    }
  }

  async function runMatch() {
    if (!selectedId) return
    setError('')
    try {
      const match = await api.post(`/matching/invoices/${selectedId}/match`, {})
      setResult(match)
      if (match.verdict !== 'clean') {
        await api.post(`/matching/invoices/${selectedId}/exceptions`, {})
      }
      await loadInvoices()
    } catch (e: any) {
      setError(e.message)
    }
  }

  return (
    <div className="space-y-6">
      {error && (
        <div className="p-3 bg-red-50 text-red-700 rounded text-sm">{error}</div>
      )}

      <div className="bg-white rounded-lg border border-slate-200 p-5">
        <h2 className="text-sm font-semibold text-slate-800 mb-4">
          Run Deterministic Matching
        </h2>
        <div className="flex gap-3">
          <select
            value={selectedId}
            onChange={(e) => setSelectedId(e.target.value)}
            className="border border-slate-300 rounded px-3 py-2 text-sm flex-1"
          >
            <option value="">Select invoice...</option>
            {invoices.map((inv) => (
              <option key={inv.id} value={inv.id}>
                {inv.invoice_number} — RM {inv.total?.toLocaleString()}
              </option>
            ))}
          </select>
          <button
            onClick={runMatch}
            disabled={!selectedId}
            className="bg-blue-600 text-white rounded px-4 py-2 text-sm hover:bg-blue-700 disabled:opacity-50"
          >
            Run Match
          </button>
        </div>
      </div>

      {result && (
        <div className="bg-white rounded-lg border border-slate-200 p-5">
          <h3 className="text-sm font-semibold text-slate-800 mb-3">
            Match Result
          </h3>
          <div className="grid grid-cols-2 md:grid-cols-4 gap-4 text-sm">
            <div>
              <div className="text-xs text-slate-500">Verdict</div>
              <div className="font-semibold">{result.verdict}</div>
            </div>
            <div>
              <div className="text-xs text-slate-500">Amount at Risk</div>
              <div className="font-semibold text-red-600">
                RM {result.amount_at_risk}
              </div>
            </div>
            <div>
              <div className="text-xs text-slate-500">Expected Total</div>
              <div className="font-semibold">RM {result.expected_total}</div>
            </div>
            <div>
              <div className="text-xs text-slate-500">Lines Verified</div>
              <div className="font-semibold">
                {result.lines_verified} / {result.lines_total}
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
