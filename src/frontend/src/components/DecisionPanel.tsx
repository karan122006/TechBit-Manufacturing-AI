import { useEffect, useState } from 'react'
import { toast } from 'sonner'
import { api } from '../api'
import Icon from '../Icon'
import EInvoiceCard, { EInvoice } from './EInvoiceCard'
import { Alert } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Table, TableBody, TableCell, TableFooter, TableHead, TableHeader, TableRow } from '@/components/ui/table'

// Shape returned by GET /invoices/{id}/decision (backend: services/payment_decision.py)
type Amounts = { subtotal: string | null; tax?: string | null; total?: string | null; tax_note?: string | null }
interface DecisionLine {
  line_no: number; description: string; sku: string | null; uom: string
  invoice: { qty: string; unit_price: string; amount: string | null }
  po: { qty: string; unit_price: string; amount: string | null } | null
  received: { received_qty: string | null; accepted_qty: string | null } | null
  payable: { qty: string; unit_price: string; amount: string | null; hold: string | null } | null
  status: string; note: string | null
}
export interface Decision {
  invoice: { id: string; number: string; status: string; currency: string; supplier: string | null; po_number: string | null
    invoice_date: string | null; due_date: string | null; payment_terms: string | null }
  recommendation: { kind: string; headline: string; reason: string; actions: string[]; pay_amount: string | null; hold_amount: string | null }
  lines: DecisionLine[]
  totals: { invoice: Amounts; po: Amounts; received: Amounts; payable: Amounts }
  checks: { key: string; label: string; ok: boolean | null; detail: string }[]
  checks_passed: number
  uncertain_fields: { field: string; value: string; confidence: string }[]
  open_exceptions: { id: string; type: string; reason: string; amount_at_risk: string | null }[]
  payment: { pay_to: string | null; due_date: string | null; role: string | null; limit: string | null; within_limit: boolean }
  trail: { at: string | null; action: string; actor: string; reason: string | null }[]
  einvoice?: EInvoice
}

const num = (v: string | null | undefined) => Number(v || 0)
const money = (v: string | null | undefined, ccy = 'RM') =>
  v == null ? '—' : `${ccy === 'MYR' ? 'RM' : ccy} ${num(v).toLocaleString('en-MY', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
const qty = (v: string | null | undefined) => (v == null ? '—' : num(v).toLocaleString('en-MY', { maximumFractionDigits: 3 }))
const label = (f: string) => f.replace(/_/g, ' ')

const TONE: Record<string, { chip: string; text: string; label: string }> = {
  pay_full: { chip: 'bg-emerald-50 text-emerald-800', text: 'text-slate-900', label: 'All checks passed' },
  pay_part: { chip: 'bg-amber-50 text-amber-800', text: 'text-slate-900', label: 'Needs your decision' },
  hold: { chip: 'bg-red-50 text-red-800', text: 'text-red-700', label: 'On hold' },
  confirm_fields: { chip: 'bg-amber-50 text-amber-800', text: 'text-slate-900', label: 'Confirm values first' },
  not_checked: { chip: 'bg-slate-100 text-slate-700', text: 'text-slate-900', label: 'Not checked yet' },
  approved: { chip: 'bg-emerald-50 text-emerald-800', text: 'text-emerald-700', label: 'Approved' },
  paid: { chip: 'bg-emerald-50 text-emerald-800', text: 'text-emerald-700', label: 'Paid' },
  rejected: { chip: 'bg-slate-100 text-slate-700', text: 'text-slate-700', label: 'Rejected' },
}

const ACTION_LABEL: Record<string, (d: Decision) => string> = {
  approve_full: (d) => `Approve ${money(d.recommendation.pay_amount, d.invoice.currency)}`,
  approve_partial: (d) => `Approve ${money(d.recommendation.pay_amount, d.invoice.currency)} · hold the rest`,
  hold_all: () => 'Hold all',
  process: () => 'Run the checks now',
}

interface Props {
  invoiceId: string
  refreshKey?: number
  onChanged?: () => void
  onOpenExceptions?: () => void
}

export default function DecisionPanel({ invoiceId, refreshKey = 0, onChanged, onOpenExceptions }: Props) {
  const [d, setD] = useState<Decision | null>(null)
  const [busy, setBusy] = useState('')
  const [err, setErr] = useState('')

  async function load() {
    setErr('')
    try { setD(await api.get<Decision>(`/invoices/${invoiceId}/decision`)) } catch (e: any) { setErr(e.message) }
  }
  useEffect(() => { setD(null); load() }, [invoiceId, refreshKey])

  async function act(action: string) {
    if (!d || busy) return
    setBusy(action === 'process' ? 'Comparing with the PO and goods receipt…' : 'Recording your decision…')
    try {
      const next = await api.post<Decision>(`/invoices/${invoiceId}/decision`, { action })
      setD(next)
      if (action === 'process') toast.success('Checks finished')
      else if (action.startsWith('reject')) toast.error('Invoice rejected', { description: next.recommendation.headline })
      else toast.success('Decision recorded', { description: next.recommendation.headline })
      onChanged?.()
    } catch (e: any) { toast.error('That did not work', { description: e.message }) } finally { setBusy('') }
  }

  async function confirmField(field: string, value: string) {
    if (busy) return
    setBusy(`Confirming ${label(field)}…`)
    try {
      await api.put(`/invoices/${invoiceId}/fields/${field}?value=${encodeURIComponent(value)}`, {})
      await load()
      onChanged?.()
    } catch (e: any) { toast.error('That did not work', { description: e.message }) } finally { setBusy('') }
  }

  if (!d) {
    return (
      <Card role="status" className="p-6 text-sm text-slate-600 flex items-center gap-2">
        {err ? <span className="text-red-700">{err}</span> : <><span className="inline-block h-4 w-4 rounded-full border-2 border-slate-300 border-t-slate-700 animate-spin" />Working out what to pay…</>}
      </Card>
    )
  }

  const r = d.recommendation
  const tone = TONE[r.kind] || TONE.not_checked
  const ccy = d.invoice.currency
  const holdNum = num(r.hold_amount)

  return (
    <div className="space-y-5">
      {/* Header */}
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="text-2xl font-bold tracking-tight text-slate-900">{d.invoice.number} · {d.invoice.supplier || 'Unverified supplier'}</h2>
          <p className="text-sm text-slate-600 mt-1">
            {[d.invoice.invoice_date && `Invoice date ${d.invoice.invoice_date}`, d.invoice.po_number, d.invoice.due_date && `Due ${d.invoice.due_date}`, d.invoice.payment_terms]
              .filter(Boolean).join(' · ')}
          </p>
        </div>
        <span className={`text-xs font-semibold px-3 py-1.5 rounded-full ${tone.chip}`}>{tone.label}</span>
      </div>

      {/* Decision */}
      <Card data-tour="review" className="p-6 flex flex-wrap gap-6 items-center justify-between">
        <div className="flex-1 min-w-[300px] space-y-2">
          <div className="eyebrow">Eunomic recommends</div>
          <p className={`text-2xl md:text-[28px] leading-tight font-semibold tracking-tight tabular ${tone.text}`}>
            {r.kind === 'pay_part'
              ? <>Pay <span className="text-emerald-700">{money(r.pay_amount, ccy)}</span> · hold <span className="text-amber-800">{money(r.hold_amount, ccy)}</span></>
              : r.kind === 'pay_full'
                ? <>Pay <span className="text-emerald-700">{money(r.pay_amount, ccy)}</span> in full</>
                : r.headline}
          </p>
          <p className="text-[15px] leading-relaxed text-slate-700">{r.reason}</p>
        </div>
        <div className="flex flex-wrap gap-2">
          {r.actions.filter((a) => a !== 'open_exceptions').map((a, i) => (
            <Button key={a} variant={a.startsWith('reject') ? 'danger' : i > 0 ? 'outline' : 'default'} onClick={() => act(a)}
              disabled={!!busy || (a.startsWith('approve') && !d.payment.within_limit)} className="min-h-[46px] px-5 text-[15px]">
              {ACTION_LABEL[a]?.(d) || a}
            </Button>
          ))}
          {(r.actions.includes('open_exceptions') || d.open_exceptions.length > 0) && onOpenExceptions && (
            <Button variant="warning" onClick={onOpenExceptions} className="min-h-[46px] text-[15px]"><Icon name="alert" />
              Resolve {d.open_exceptions.length} exception{d.open_exceptions.length === 1 ? '' : 's'}
            </Button>
          )}
        </div>
        {r.actions.some((a) => a.startsWith('approve')) && !d.payment.within_limit && (
          <p className="w-full text-sm text-amber-800">This amount is above your approval limit ({money(d.payment.limit, ccy)}). A controller needs to approve it.</p>
        )}
      </Card>

      {busy && <div role="status" aria-live="polite" className="p-3 rounded-lg bg-indigo-50 border border-indigo-200 text-indigo-800 text-sm flex items-center gap-2"><span className="inline-block h-4 w-4 rounded-full border-2 border-indigo-300 border-t-indigo-700 animate-spin" />{busy}</div>}
      {err && <Alert variant="destructive">{err}</Alert>}

      {/* Values to confirm */}
      {d.uncertain_fields.length > 0 && (
        <Card className="!border-amber-300 p-5 space-y-3">
          <h3 className="text-base font-semibold text-slate-900">Check these against the document</h3>
          <div className="flex flex-col divide-y divide-slate-100">
            {d.uncertain_fields.map((f) => (
              <div key={f.field} className="flex flex-wrap items-center justify-between gap-3 py-2">
                <div>
                  <div className="text-sm font-medium text-slate-900 capitalize">{label(f.field)}</div>
                  <div className="text-xs text-amber-800">Read {Math.round(num(f.confidence) * 100)}% sure</div>
                </div>
                <div className="flex items-center gap-3">
                  <span className="font-semibold text-slate-900">{f.value}</span>
                  <Button variant="outline" onClick={() => confirmField(f.field, f.value)} disabled={!!busy}
                    className="min-h-[36px] border-amber-600 bg-amber-50 text-amber-900 font-semibold">
                    Confirm
                  </Button>
                </div>
              </div>
            ))}
          </div>
          <p className="text-xs text-slate-600">Wrong value? Correct it in the field list below, next to the document.</p>
        </Card>
      )}

      <div className="flex flex-wrap gap-5 items-start">
        <div className="flex-[999_1_640px] min-w-0 space-y-5">
          {/* Claimed vs known */}
          <Card className="overflow-hidden">
            <div className="px-5 pt-4 pb-1"><h3 className="text-base font-semibold text-slate-900">What the invoice claims vs what we know</h3></div>
            <div className="overflow-x-auto">
              <Table className="tabular-nums">
                <TableHeader>
                  <TableRow className="text-[11px] uppercase tracking-wider text-slate-600 text-left">
                    <TableHead scope="col" className="px-4 py-3 font-semibold w-[18%]">Item</TableHead>
                    <TableHead scope="col" className="px-4 py-3 font-semibold w-[21%]">Invoice says</TableHead>
                    <TableHead scope="col" className="px-4 py-3 font-semibold w-[19%]">We ordered · PO</TableHead>
                    <TableHead scope="col" className="px-4 py-3 font-semibold w-[21%]">Received &amp; accepted</TableHead>
                    <TableHead scope="col" className="px-4 py-3 font-semibold w-[21%] text-right text-emerald-800">We'll pay</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {d.lines.map((ln) => {
                    const short = ln.payable && num(ln.payable.hold) > 0
                    const priceOff = ln.status === 'price_variance'
                    return (
                      <TableRow key={ln.line_no} className="border-t border-slate-200 [&>*]:align-top">
                        <TableHead scope="row" className="px-4 py-3 font-semibold text-slate-900">{ln.description}<div className="text-xs font-normal text-slate-600">{[ln.sku, ln.uom].filter(Boolean).join(' · ')}</div></TableHead>
                        <TableCell className="px-4 py-3"><div className="font-semibold whitespace-nowrap">{qty(ln.invoice.qty)} × {money(ln.invoice.unit_price, ccy)}</div><div>{money(ln.invoice.amount, ccy)}</div></TableCell>
                        <TableCell className="px-4 py-3">{ln.po
                          ? <><div className="font-semibold whitespace-nowrap">{qty(ln.po.qty)} × {money(ln.po.unit_price, ccy)}</div><div className={priceOff ? 'text-amber-800' : 'text-slate-600'}>{priceOff ? 'price differs' : 'price matches'}</div></>
                          : <span className="text-red-700">No matching PO line</span>}</TableCell>
                        <TableCell className="px-4 py-3">{ln.received
                          ? <><div className={`font-semibold ${short ? 'text-amber-800' : ''}`}>{qty(ln.received.accepted_qty)} accepted</div><div className="text-xs text-slate-600">{qty(ln.received.received_qty)} received on PO line</div></>
                          : <span className="text-slate-600">Not checked yet</span>}</TableCell>
                        <TableCell className="px-4 py-3 text-right">{ln.payable
                          ? <><div className="font-semibold whitespace-nowrap">{qty(ln.payable.qty)} × {money(ln.payable.unit_price, ccy)}</div><div className="font-semibold text-emerald-700">{money(ln.payable.amount, ccy)}</div></>
                          : <span className="text-slate-600">—</span>}</TableCell>
                      </TableRow>
                    )
                  })}
                </TableBody>
                <TableFooter>
                  <TableRow className="border-t border-slate-200">
                    <TableHead scope="row" className="px-4 py-2.5 text-slate-600">Subtotal</TableHead>
                    <TableCell className="px-4 py-2.5">{money(d.totals.invoice.subtotal, ccy)}</TableCell>
                    <TableCell className="px-4 py-2.5">{money(d.totals.po.subtotal, ccy)}</TableCell>
                    <TableCell className="px-4 py-2.5">{money(d.totals.received.subtotal, ccy)}</TableCell>
                    <TableCell className="px-4 py-2.5 text-right font-semibold">{money(d.totals.payable.subtotal, ccy)}</TableCell>
                  </TableRow>
                  <TableRow className="border-t border-slate-200">
                    <TableHead scope="row" className="px-4 py-2.5 text-slate-600">Tax</TableHead>
                    <TableCell className="px-4 py-2.5">{money(d.totals.invoice.tax, ccy)}</TableCell>
                    <TableCell className="px-4 py-2.5 text-slate-600">{d.totals.po.tax_note || '—'}</TableCell>
                    <TableCell className="px-4 py-2.5">{money(d.totals.received.tax, ccy)}</TableCell>
                    <TableCell className="px-4 py-2.5 text-right font-semibold">{money(d.totals.payable.tax, ccy)}</TableCell>
                  </TableRow>
                  <TableRow className="border-t border-slate-200">
                    <TableHead scope="row" className="px-4 py-3 font-bold">Total</TableHead>
                    <TableCell className="px-4 py-3 font-bold">{money(d.totals.invoice.total, ccy)}</TableCell>
                    <TableCell className="px-4 py-3 text-slate-600">{d.totals.po.subtotal ? `${money(d.totals.po.subtotal, ccy)} + tax` : '—'}</TableCell>
                    <TableCell className="px-4 py-3 font-semibold">{money(d.totals.received.total, ccy)}</TableCell>
                    <TableCell className="px-4 py-3 text-right font-bold text-emerald-700 text-base">{money(d.totals.payable.total, ccy)}</TableCell>
                  </TableRow>
                </TableFooter>
              </Table>
            </div>
            {holdNum > 0 && (
              <div className="mx-5 mb-5 mt-1 p-3 rounded-lg bg-amber-50 text-amber-900 text-sm">
                <b>{money(r.hold_amount, ccy)} held</b> — billed but not accepted (with its share of tax). It stays held until the supplier sends a credit note or replacement goods pass inspection.
              </div>
            )}
          </Card>

          {/* Checks */}
          <Card className="p-5 space-y-3">
            <h3 className="text-base font-semibold text-slate-900">What Eunomic checked · {d.checks_passed} of {d.checks.length} pass</h3>
            <ul className="grid grid-cols-1 md:grid-cols-2 gap-x-6 gap-y-2.5 text-sm">
              {d.checks.map((c) => (
                <li key={c.key} className="flex gap-2.5">
                  <span aria-hidden="true" className={`font-bold ${c.ok === true ? 'text-emerald-700' : c.ok === false ? 'text-amber-700' : 'text-slate-500'}`}>{c.ok === true ? '✓' : c.ok === false ? '!' : '–'}</span>
                  <div><span className="sr-only">{c.ok === true ? 'Passed: ' : c.ok === false ? 'Problem: ' : 'Not checked: '}</span><b className="font-semibold text-slate-900">{c.label}</b><div className="text-slate-600">{c.detail}</div></div>
                </li>
              ))}
            </ul>
          </Card>
        </div>

        <aside className="flex-[1_1_320px] min-w-0 space-y-5">
          {d.einvoice && (
            <EInvoiceCard key={`${invoiceId}-${refreshKey}`} invoiceId={invoiceId} initial={d.einvoice}
              canReject={['admin', 'controller', 'manager'].includes(d.payment.role || '')} onChanged={load} />
          )}
          <Card className="p-5 space-y-2.5 text-sm">
            <h3 className="text-base font-semibold text-slate-900">If you approve</h3>
            <div className="flex justify-between gap-3"><span className="text-slate-600">Pay</span><b className="text-emerald-700">{money(r.pay_amount, ccy)}</b></div>
            {holdNum > 0 && <div className="flex justify-between gap-3"><span className="text-slate-600">Held</span><span className="font-semibold text-amber-800">{money(r.hold_amount, ccy)}</span></div>}
            <div className="flex justify-between gap-3"><span className="text-slate-600">To</span><span>{d.payment.pay_to || 'Supplier account on file'}</span></div>
            <div className="flex justify-between gap-3"><span className="text-slate-600">By</span><span>{d.payment.due_date || 'No due date'}</span></div>
            <div className="flex justify-between gap-3"><span className="text-slate-600">Your limit</span><span>{d.payment.limit ? money(d.payment.limit, ccy) : 'No limit'} · {d.payment.within_limit ? 'within limit' : 'above limit'}</span></div>
          </Card>
          <Card className="p-5 space-y-2 text-sm">
            <h3 className="text-base font-semibold text-slate-900">Trail</h3>
            {d.trail.length === 0 && <p className="text-slate-600">No recorded steps yet.</p>}
            {d.trail.map((t, i) => (
              <div key={i} className="flex gap-2.5">
                <span aria-hidden="true" className="text-emerald-700">●</span>
                <span><span className="text-slate-600">{t.at ? new Date(t.at).toLocaleString('en-MY', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }) : ''}</span> · {t.reason || t.action}</span>
              </div>
            ))}
          </Card>
        </aside>
      </div>
    </div>
  )
}
