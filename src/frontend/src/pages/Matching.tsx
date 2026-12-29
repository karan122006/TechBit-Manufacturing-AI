import { useEffect, useState } from 'react'
import { toast } from 'sonner'
import { api } from '../api'
import { Invoice, fmtMoney } from '../types'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import SelectField from '../components/SelectField'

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
    try {
      const match = await api.post(`/matching/invoices/${selectedId}/match`, {})
      setResult(match)
      if (match.verdict === 'clean') toast.success('Matched clean')
      else {
        toast.warning('Differences found', { description: 'An exception was opened for someone to decide.' })
        await api.post(`/matching/invoices/${selectedId}/exceptions`, {})
      }
      await loadInvoices()
    } catch (e: any) {
      toast.error('That did not work', { description: e.message })
    }
  }

  return (
    <div className="space-y-6">
      {error && (
        <Alert variant="destructive">{error}</Alert>
      )}

      <Card data-tour="matching" className="p-5">
        <h2 className="text-[15px] font-semibold text-slate-900 mb-4">
          Run matching
        </h2>
        <div className="flex max-w-2xl gap-3">
          <SelectField aria-label="Invoice" value={selectedId} onValueChange={setSelectedId} placeholder="Choose an invoice"
            options={invoices.map((inv) => ({ value: inv.id, label: `${inv.invoice_number}, ${fmtMoney(inv.total)}` }))} />
          <Button
            onClick={runMatch}
            disabled={!selectedId}
          >
            Run matching
          </Button>
        </div>
      </Card>

      {result && (
        <Card className="p-5">
          <h3 className="text-[15px] font-semibold text-slate-900 mb-3">
            Result
          </h3>
          <div className="grid grid-cols-2 md:grid-cols-4 gap-4 text-sm">
            <div>
              <div className="text-xs text-slate-500">Verdict</div>
              <div className="font-semibold">{result.verdict}</div>
            </div>
            <div>
              <div className="text-xs text-slate-500">At risk</div>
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
        </Card>
      )}
    </div>
  )
}
