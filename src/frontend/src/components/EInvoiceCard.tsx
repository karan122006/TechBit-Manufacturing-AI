import { useState } from 'react'
import { toast } from 'sonner'
import { api } from '../api'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Textarea } from '@/components/ui/textarea'

// The e-invoice behind this invoice on MyInvois, and the 72-hour window to reject it.
export interface EInvoice {
  uid: string | null; state: string; connected: boolean; needs: string | null
  checked_at: string | null; rejected_at: string | null; reject_reason: string | null
  validated_at: string | null; reject_by: string | null; hours_left: number | null; open: boolean | null
  checks?: { key: string; label: string; ours: string | null; myinvois: string | null; ok: boolean | null }[]
  problems?: number
}

const when = (iso: string | null) => iso ? new Date(iso).toLocaleString('en-MY', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }) : ''

function timeLeft(h: number | null): string {
  if (h == null) return ''
  if (h <= 0) return 'window closed'
  if (h < 1) return `${Math.round(h * 60)} min left`
  return h < 24 ? `${Math.floor(h)} h left` : `${Math.floor(h / 24)} d ${Math.floor(h % 24)} h left`
}

export default function EInvoiceCard({ invoiceId, initial, canReject, onChanged }: {
  invoiceId: string; initial: EInvoice; canReject: boolean; onChanged?: () => void
}) {
  const [e, setE] = useState<EInvoice>(initial)
  const [busy, setBusy] = useState('')
  const [err, setErr] = useState('')
  const [reason, setReason] = useState('')
  const [asking, setAsking] = useState(false)

  async function check() {
    setBusy('Asking MyInvois…'); setErr('')
    try { setE(await api.post<EInvoice>(`/invoices/${invoiceId}/einvoice/check`)); toast.success('Checked on MyInvois') } catch (x: any) { setErr(x.message) } finally { setBusy('') }
  }
  async function reject() {
    setBusy('Sending the rejection to MyInvois…'); setErr('')
    try { setE({ ...e, ...(await api.post<EInvoice>(`/invoices/${invoiceId}/einvoice/reject`, { reason })) }); setAsking(false); toast.error('E-invoice rejected', { description: 'MyInvois will tell the supplier.' }); onChanged?.() }
    catch (x: any) { setErr(x.message) } finally { setBusy('') }
  }

  if (!e.uid) {
    return (
      <Card role="region" className="p-5 text-sm space-y-1.5" aria-labelledby="einv-h">
        <h3 id="einv-h" className="text-base font-semibold text-slate-900">E-invoice</h3>
        <p className="text-slate-600">No MyInvois UID found on this invoice. Ask the supplier for the validated e-invoice if they are required to issue one.</p>
      </Card>
    )
  }

  const urgent = e.open && e.hours_left != null && e.hours_left < 24
  const problems = (e.checks || []).filter((c) => c.ok === false)
  return (
    <section className={`rounded-xl border bg-card shadow-card p-5 text-sm space-y-3 ${urgent && problems.length ? '!border-amber-300' : ''}`} aria-labelledby="einv-h">
      <div className="flex items-baseline justify-between gap-3">
        <h3 id="einv-h" className="text-base font-semibold text-slate-900">E-invoice</h3>
        {e.open != null && !e.rejected_at && (
          <span className={`text-xs font-semibold px-2 py-0.5 rounded-full ${e.open ? (urgent ? 'bg-amber-50 text-amber-800' : 'bg-slate-100 text-slate-700') : 'bg-slate-100 text-slate-500'}`}>
            {timeLeft(e.hours_left)}
          </span>
        )}
      </div>
      <div className="font-mono text-xs text-slate-600 break-all">{e.uid}</div>

      {e.rejected_at ? (
        <p className="text-slate-700">Rejection requested {when(e.rejected_at)}. The supplier must cancel it and issue a correct one. Reason sent: “{e.reject_reason}”</p>
      ) : e.state === 'not_checked' ? (
        <p className="text-slate-600">Not looked up on MyInvois yet.</p>
      ) : (
        <p className="text-slate-700">
          {e.state === 'valid' ? 'Valid on MyInvois' : `MyInvois status: ${e.state}`}
          {e.validated_at && <> · validated {when(e.validated_at)}{e.open ? <>; reject by <b>{when(e.reject_by)}</b></> : '; the 72 hours have passed, so corrections need a credit note'}</>}
        </p>
      )}

      {problems.length > 0 && (
        <ul className="space-y-1">
          {problems.map((c) => (
            <li key={c.key} className="text-amber-800"><b>{c.label}:</b> invoice says {c.ours ?? '—'}, MyInvois says {c.myinvois ?? '—'}</li>
          ))}
        </ul>
      )}
      {e.checks && problems.length === 0 && <p className="text-emerald-800">Amount, invoice number and both TINs match MyInvois.</p>}

      {!e.connected && <p className="text-slate-500">To look this up, {e.needs === 'company TIN' ? 'add your company TIN on the Team page' : 'MyInvois must be connected on this server'}.</p>}
      {err && <p role="alert" className="text-red-700">{err}</p>}
      {busy && <p role="status" className="text-slate-600">{busy}</p>}

      <div className="flex flex-wrap gap-2">
        {e.connected && !e.rejected_at && <Button variant="outline" disabled={!!busy} onClick={check}>{e.checked_at ? 'Check again' : 'Check on MyInvois'}</Button>}
        {e.connected && canReject && e.open && !e.rejected_at && !asking && (
          <Button variant="ghost" className="text-red-700" disabled={!!busy} onClick={() => setAsking(true)}>Reject e-invoice…</Button>
        )}
      </div>
      {asking && (
        <div className="space-y-2">
          <label htmlFor="einv-reason" className="block font-medium text-slate-800">Why is it wrong? The supplier sees this.</label>
          <Textarea id="einv-reason" rows={2} value={reason} onChange={(x) => setReason(x.target.value)}
            placeholder="e.g. Billed 1,000 pcs; only 600 passed inspection" />
          <p className="text-xs text-slate-500">You can reject only once. The supplier then cancels it on MyInvois.</p>
          <div className="flex gap-2">
            <Button disabled={!!busy || reason.trim().length < 5} onClick={reject}>Send rejection</Button>
            <Button variant="ghost" onClick={() => setAsking(false)}>Cancel</Button>
          </div>
        </div>
      )}
    </section>
  )
}
