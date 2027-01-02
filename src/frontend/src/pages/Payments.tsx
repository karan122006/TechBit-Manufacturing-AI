import { useEffect, useState } from 'react'
import { rowState } from '../useApi'
import { toast } from 'sonner'
import { api } from '../api'
import { Invoice, Payment, fmtMoney } from '../types'
import StatusBadge from '../components/StatusBadge'
import { Alert } from '@/components/ui/alert'
import Icon from '../Icon'
import SelectField from '../components/SelectField'
import { above0, Field, TextField, useForm } from '@/lib/form'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'

export default function Payments() {
  const [payments, setPayments] = useState<Payment[]>([])
  const [invoices, setInvoices] = useState<Invoice[]>([])
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  const form = useForm({ invoiceId: '', amount: '', reference: '' }, (v) => {
    const left = Number(invoices.find((i) => i.id === v.invoiceId)?.remaining_amount ?? Infinity)
    return {
      invoiceId: !v.invoiceId && 'Choose an approved invoice',
      amount: above0(v.amount, 'an amount') || (Number(v.amount) > left && `Only ${fmtMoney(left)} is left to pay on this invoice`),
    }
  })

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
    } catch (e: any) {
      setError(e.message)
    } finally {
      setLoading(false)
    }
  }

  async function record() {
    const { invoiceId, amount, reference } = form.values
    try {
      const params = new URLSearchParams({ invoice_id: invoiceId, amount })
      if (reference.trim()) params.append('reference', reference.trim())
      await api.post(`/payments?${params.toString()}`, {})
      toast.success(`Payment of ${fmtMoney(amount)} recorded`, { description: 'For your records only. No money was moved.' })
      form.reset()
      await loadData()
    } catch (e: any) {
      toast.error('That did not work', { description: e.message })
    }
  }

  const payableInvoices = invoices.filter(
    (i) => i.status === 'approved' || i.status === 'partially_paid',
  )

  return (
    <div className="space-y-6">
      {error && (
        <Alert variant="destructive">{error}</Alert>
      )}

      <Card data-tour="payments" className="p-5">
        <h2 className="text-[15px] font-semibold text-slate-900 mb-2">
          Record a payment
        </h2>
        <p className="text-xs text-slate-500 mb-4">
          Records a payment against an approved invoice. Does not move money.
        </p>
        <form noValidate onSubmit={form.submit(record)} className="grid grid-cols-1 items-start gap-4 md:grid-cols-[1.5fr_1fr_1fr_auto]">
          <Field form={form} name="invoiceId" label="Approved invoice">
            <SelectField value={form.values.invoiceId} placeholder={payableInvoices.length ? 'Choose an invoice' : 'No approved invoices to pay'} disabled={!payableInvoices.length}
              onValueChange={(invoiceId) => form.set({ invoiceId, amount: String(invoices.find((i) => i.id === invoiceId)?.remaining_amount ?? '') })}
              options={payableInvoices.map((i) => ({ value: i.id, label: `${i.invoice_number}, ${fmtMoney(i.remaining_amount ?? i.total)} left` }))} />
          </Field>
          <TextField form={form} name="amount" label="Amount (RM)" type="number" min="0" step="0.01" />
          <TextField form={form} name="reference" label="Reference (optional)" placeholder="TT-001" maxLength={255} />
          <Button type="submit" className="md:mt-7"><Icon name="wallet" />Record payment</Button>
        </form>
      </Card>

      <Card className="overflow-hidden">
        <Table>
          <TableHeader className="bg-slate-50 text-slate-600">
            <TableRow>
              <TableHead className="px-4 py-3">Invoice</TableHead>
              <TableHead className="px-4 py-3">Amount</TableHead>
              <TableHead className="px-4 py-3">Date</TableHead>
              <TableHead className="px-4 py-3">Reference</TableHead>
              <TableHead className="px-4 py-3">Status</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {rowState(loading, '', payments.length === 0, 'No payments recorded yet.') ? (
              <TableRow>
                <TableCell colSpan={5} role="status" className="px-4 py-6 text-center text-slate-500">
                  {rowState(loading, '', payments.length === 0, 'No payments recorded yet.')}
                </TableCell>
              </TableRow>
            ) : (
              payments.map((p) => (
                <TableRow key={p.id}>
                  <TableCell className="px-4 py-3 font-medium text-slate-800">
                    {invoices.find((i) => i.id === p.invoice_id)?.invoice_number ||
                      p.invoice_id.slice(0, 8)}
                  </TableCell>
                  <TableCell className="px-4 py-3 text-slate-600">
                    {fmtMoney(p.amount)}
                  </TableCell>
                  <TableCell className="px-4 py-3 text-slate-600">{p.payment_date}</TableCell>
                  <TableCell className="px-4 py-3 text-slate-600">
                    {p.reference || '-'}
                  </TableCell>
                  <TableCell className="px-4 py-3">
                    <StatusBadge status={p.status} />
                  </TableCell>
                </TableRow>
              ))
            )}
          </TableBody>
        </Table>
      </Card>
    </div>
  )
}
