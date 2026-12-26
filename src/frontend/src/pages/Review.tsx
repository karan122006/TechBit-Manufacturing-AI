import { useEffect, useState, useCallback } from 'react'
import { api } from '../api'
import { ExceptionItem, FieldEvidence, Invoice, InvoiceEntity, PurchaseOrder, fmtMoney } from '../types'
import { PageKey } from '../Layout'
import DecisionPanel from '../components/DecisionPanel'
import CapturedData from '../components/CapturedData'

interface ReviewProps {
  initialInvoiceId?: string | null
  onNavigate?: (page: PageKey, filter?: string) => void
}

export default function Review({ initialInvoiceId, onNavigate }: ReviewProps) {
  const [invoices, setInvoices] = useState<Invoice[]>([])
  const [selectedId, setSelectedId] = useState(initialInvoiceId || '')
  const [invoice, setInvoice] = useState<Invoice | null>(null)
  const [exceptions, setExceptions] = useState<ExceptionItem[]>([])
  const [po, setPo] = useState<PurchaseOrder | null>(null)
  const [pageImg, setPageImg] = useState('')
  const [activeField, setActiveField] = useState<string | null>(null)
  const [editVal, setEditVal] = useState('')
  const [msg, setMsg] = useState('')
  const [err, setErr] = useState('')
  // What the screen is doing right now ('' = idle). Shown as a status bar; disables actions.
  const [busy, setBusy] = useState('')
  const [allDone, setAllDone] = useState(false)
  // Bumped after any field save so the decision panel recomputes what to pay
  const [decisionKey, setDecisionKey] = useState(0)

  useEffect(() => {
  }, [])

  useEffect(() => {
    if (initialInvoiceId) setSelectedId(initialInvoiceId)
  }, [initialInvoiceId])

  async function refreshInvoices(): Promise<Invoice[]> {
    const list = await api.get<Invoice[]>('/invoices')
    setInvoices(list)
    return list
  }

  useEffect(() => {
    setBusy('Loading invoices…')
    refreshInvoices().then((list) => {
      if (!selectedId && list.length) {
        const firstNeedsReview = list.find((i) => i.status === 'extraction_review')
        setSelectedId((firstNeedsReview || list[0]).id)
      }
    }).catch((e) => setErr(e.message)).finally(() => setBusy(''))
  }, [])

  useEffect(() => {
    if (selectedId) loadDetail(selectedId)
  }, [selectedId])

  const sortedFields = (invoice?.fields || [])
    // Show latest version per field, sorted alphabetically
    .reduce((acc: Record<string, any>, f) => {
      if (!acc[f.field] || f.version > acc[f.field].version) acc[f.field] = f
      return acc
    }, {})
  const fieldList = Object.values(sortedFields).sort((a: any, b: any) => a.field.localeCompare(b.field)) as any[]

  function getEvidence(f: any): FieldEvidence | null {
    if (!f?.bbox) return null
    try { return JSON.parse(f.bbox) } catch { return null }
  }

  function isLowConf(f: any) {
    return f.validation_status !== 'validated' || Number(f.confidence) < 0.75
  }

  function latestFields(inv: Invoice | null): any[] {
    const latest: Record<string, any> = {}
    for (const f of inv?.fields || []) {
      if (!latest[f.field] || f.version > latest[f.field].version) latest[f.field] = f
    }
    return Object.values(latest).sort((a: any, b: any) => a.field.localeCompare(b.field))
  }

  const needsReview = invoices.filter((i) => i.status === 'extraction_review')
  const otherInvoices = invoices.filter((i) => i.status !== 'extraction_review')
  const nextNeedingReview = needsReview.find((i) => i.id !== selectedId)

  function goToNextNeedingReview() {
    if (nextNeedingReview) setSelectedId(nextNeedingReview.id)
  }

  async function loadDetail(id: string, opts: { keepMsg?: boolean } = {}): Promise<Invoice | null> {
    setErr('')
    if (!opts.keepMsg) { setMsg(''); setAllDone(false) }
    setBusy((b) => b || 'Loading invoice…')
    try {
      const inv = await api.get<Invoice>(`/invoices/${id}`)
      setInvoice(inv)
      try {
        const exList = await api.get<ExceptionItem[]>(`/exceptions?invoice_id=${id}`)
        setExceptions(exList)
      } catch {
        setExceptions(inv.exceptions || [])
      }
      if (inv.po_id) {
        const poData = await api.get<PurchaseOrder>(`/purchase-orders/${inv.po_id}`)
        setPo(poData)
      } else setPo(null)

      // Render page 1 image via authenticated fetch
      if (inv.document_id) {
        const res = await fetch(`/api/v1/documents/${inv.document_id}/page-image?page=1`, {
          headers: { Authorization: `Bearer ${localStorage.getItem('techbit_token')}` },
        })
        if (res.ok) {
          const blob = await res.blob()
          setPageImg((old) => { if (old) URL.revokeObjectURL(old); return URL.createObjectURL(blob) })
        } else setPageImg('')
      }

      // Auto-select first low-confidence field for fast review
      const latest: Record<string, any> = {}
      for (const f of inv.fields || []) {
        if (!latest[f.field] || f.version > latest[f.field].version) latest[f.field] = f
      }
      const flist = Object.values(latest) as any[]
      const firstLow = flist.find((f) => isLowConf(f))
      setActiveField(firstLow ? firstLow.field : (flist[0]?.field || null))
      setEditVal(firstLow ? firstLow.value : (flist[0]?.value || ''))
      return inv
    } catch (e: any) {
      setErr(e.message)
      return null
    } finally {
      setBusy('')
    }
  }

  function selectField(fname: string) {
    setActiveField(fname)
    const f = fieldList.find((x) => x.field === fname)
    if (f) setEditVal(f.value)
  }

  const acceptCurrentAndNext = useCallback(async () => {
    if (!invoice || !activeField || busy) return
    const f = fieldList.find((x) => x.field === activeField)
    if (!f) return
    const oldVal = String(f.value ?? '')
    const newVal = String(editVal || f.value || '')
    const changed = newVal.trim() !== oldVal.trim()
    const field = activeField
    try {
      setBusy(`Saving ${field}…`)
      await api.put(`/invoices/${invoice.id}/fields/${field}?value=${encodeURIComponent(newVal)}`, {})
      setBusy('Checking the invoice again…')
      const fresh = await loadDetail(invoice.id, { keepMsg: true })
      await refreshInvoices()
      setDecisionKey((k) => k + 1)
      const what = changed ? `${field} changed ${oldVal} → ${newVal}` : `${field} confirmed (unchanged)`
      const fields = latestFields(fresh)
      const lows = fields.filter((x) => isLowConf(x))
      const idx = fields.findIndex((x) => x.field === field)
      const nextLow = fields.slice(idx + 1).find((x) => isLowConf(x)) || lows[0]
      if (nextLow) {
        setActiveField(nextLow.field)
        setEditVal(nextLow.value)
        setAllDone(false)
        setMsg(`✓ ${what}. Next to review: ${nextLow.field} (${lows.length} left on this invoice).`)
      } else {
        setActiveField(field)
        setAllDone(true)
        setMsg(`✓ ${what}. All fields on this invoice are confirmed — status: ${fresh?.status ?? 'unchanged'}.`)
      }
    } catch (e: any) {
      setErr(e.message)
    } finally {
      setBusy('')
    }
  }, [invoice, activeField, editVal, fieldList, busy])

  const acceptAll = useCallback(async () => {
    if (!invoice || busy) return
    const lows = fieldList.filter((x) => isLowConf(x))
    if (!lows.length) {
      setAllDone(true)
      setMsg('Nothing to accept — every field on this invoice is already confirmed.')
      return
    }
    try {
      for (let n = 0; n < lows.length; n++) {
        setBusy(`Confirming ${n + 1} of ${lows.length} fields (${lows[n].field})…`)
        await api.put(`/invoices/${invoice.id}/fields/${lows[n].field}?value=${encodeURIComponent(lows[n].value)}`, {})
      }
      setBusy('Checking the invoice again…')
      const fresh = await loadDetail(invoice.id, { keepMsg: true })
      await refreshInvoices()
      setDecisionKey((k) => k + 1)
      setAllDone(true)
      setMsg(`✓ Confirmed ${lows.length} field(s): ${lows.map((x) => x.field).join(', ')}. Status: ${fresh?.status ?? 'unchanged'}.`)
    } catch (e: any) {
      setErr(e.message)
    } finally {
      setBusy('')
    }
  }, [invoice, fieldList, busy])

  // Keyboard shortcuts
  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (!invoice || busy) return
      const tag = (e.target as HTMLElement)?.tagName
      if (tag === 'INPUT' || tag === 'TEXTAREA') {
        if (e.key === 'Enter' && e.altKey) { e.preventDefault(); acceptCurrentAndNext() }
        return
      }
      if (!fieldList.length) return
      const idx = fieldList.findIndex((x) => x.field === activeField)
      if (e.key === 'ArrowDown' || e.key === 'j') {
        e.preventDefault()
        const next = fieldList[(idx + 1) % fieldList.length]
        selectField(next.field)
      } else if (e.key === 'ArrowUp' || e.key === 'k') {
        e.preventDefault()
        const prev = fieldList[(idx - 1 + fieldList.length) % fieldList.length]
        selectField(prev.field)
      } else if (e.key === 'Enter' || e.key === 'a') {
        e.preventDefault()
        acceptCurrentAndNext()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [invoice, activeField, fieldList, editVal, acceptCurrentAndNext, busy])

  const activeF = fieldList.find((x) => x.field === activeField)
  const activeEv = activeF ? getEvidence(activeF) : null

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <select value={selectedId} disabled={!!busy} onChange={(e) => setSelectedId(e.target.value)} className="border border-slate-300 rounded-lg px-3 py-1.5 text-sm disabled:opacity-60">
          <option value="">Select invoice...</option>
          <optgroup label={`Needs review (${needsReview.length})`}>
            {needsReview.map((inv) => (
              <option key={inv.id} value={inv.id}>{inv.invoice_number} — {fmtMoney(inv.total)} (needs review)</option>
            ))}
          </optgroup>
          <optgroup label={`Other invoices (${otherInvoices.length})`}>
            {otherInvoices.map((inv) => (
              <option key={inv.id} value={inv.id}>{inv.invoice_number} — {fmtMoney(inv.total)} ({inv.status})</option>
            ))}
          </optgroup>
        </select>
        <span className={`text-xs px-2 py-1 rounded ${needsReview.length ? 'bg-amber-50 text-amber-800' : 'bg-emerald-50 text-emerald-800'}`}>
          {needsReview.length ? `${needsReview.length} invoice(s) need review` : 'No invoices need review'}
        </span>
        {fieldList.some((x) => isLowConf(x)) && <button onClick={acceptAll} disabled={!!busy} className="text-xs bg-slate-900 text-white px-3 py-1.5 rounded hover:bg-slate-800 disabled:opacity-60 disabled:cursor-wait">Confirm all flagged fields</button>}
      </div>

      {busy && (
        <div role="status" aria-live="polite" className="p-3 bg-indigo-50 text-indigo-800 rounded-lg text-sm flex items-center gap-2 border border-indigo-200">
          <span className="inline-block h-4 w-4 rounded-full border-2 border-indigo-300 border-t-indigo-700 animate-spin" />
          {busy}
        </div>
      )}
      {err && <div className="p-3 bg-red-50 text-red-700 rounded-lg text-sm">{err}</div>}
      {msg && !busy && (
        <div className="p-3 bg-blue-50 text-blue-800 rounded-lg text-sm flex flex-wrap items-center gap-3">
          <span>{msg}</span>
          {allDone && (nextNeedingReview ? (
            <button onClick={goToNextNeedingReview} className="ml-auto text-xs bg-slate-900 text-white px-3 py-1 rounded hover:bg-slate-800">
              Next invoice needing review → {nextNeedingReview.invoice_number}
            </button>
          ) : (
            <span className="ml-auto text-xs text-green-700">No other invoices need review.</span>
          ))}
        </div>
      )}

      {selectedId && (
        <DecisionPanel
          invoiceId={selectedId}
          refreshKey={decisionKey}
          onChanged={() => { refreshInvoices().catch(() => {}); loadDetail(selectedId, { keepMsg: true }) }}
          onOpenExceptions={onNavigate ? () => onNavigate('exceptions', 'open') : undefined}
        />
      )}

      {invoice && (
        <h3 className="pt-2 text-base font-semibold text-slate-900">Document and extracted fields</h3>
      )}
      {invoice && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
          {/* LEFT: Document image with bbox highlight overlay */}
          <div className="card p-4">
            <h3 className="text-[15px] font-semibold text-slate-900 mb-2">Document</h3>
            {pageImg ? (
              <div className="relative inline-block w-full">
                <img src={pageImg} alt="Invoice page" className="w-full h-auto rounded-lg border border-slate-200" />
                {activeEv && activeEv.norm_bbox && activeEv.norm_bbox.length === 4 && (
                  <div
                    style={{
                      position: 'absolute',
                      left: `${activeEv.norm_bbox[0] * 100}%`,
                      top: `${activeEv.norm_bbox[1] * 100}%`,
                      width: `${(activeEv.norm_bbox[2] - activeEv.norm_bbox[0]) * 100}%`,
                      height: `${(activeEv.norm_bbox[3] - activeEv.norm_bbox[1]) * 100}%`,
                    }}
                    className="border-2 border-red-500 bg-red-500/20 pointer-events-none rounded-sm"
                  />
                )}
              </div>
            ) : (
              <div className="text-xs text-slate-500 p-8 text-center border border-dashed rounded-lg">No document image preview available</div>
            )}
            <div className="mt-2 text-xs text-slate-500">
              {(activeEv as any)?.confirmed_by === 'human' && activeEv?.text
                ? `Confirmed by you · Source text: "${activeEv.text}"`
                : activeEv?.text && activeEv?.source !== 'human'
                  ? `Source text: "${activeEv.text}"`
                  : activeEv?.source === 'human' ? 'Value entered manually by user (no location on the document)' : 'Click a field on the right to highlight its source'}
            </div>
          </div>

          {/* RIGHT: Exceptions, extracted fields + matching summary */}
          <div className="space-y-4">
            <div className="card p-4" data-testid="review-exceptions-panel">
              <div className="flex items-center justify-between mb-3">
                <h3 className="text-[15px] font-semibold text-slate-900">
                  Exceptions ({exceptions.filter((e) => e.status !== 'resolved' && e.status !== 'rejected').length} open)
                </h3>
                {onNavigate && (
                  <button
                    onClick={() => onNavigate('exceptions', 'open')}
                    className="text-xs bg-slate-900 text-white px-2.5 py-1 rounded hover:bg-slate-900"
                  >
                    Open exceptions
                  </button>
                )}
              </div>
              {exceptions.length === 0 ? (
                <div className="text-xs text-slate-500">No exceptions recorded on this invoice.</div>
              ) : (
                <div className="space-y-2">
                  {[...exceptions]
                    .sort((a, b) => {
                      const aOpen = a.status !== 'resolved' && a.status !== 'rejected' ? 0 : 1
                      const bOpen = b.status !== 'resolved' && b.status !== 'rejected' ? 0 : 1
                      return aOpen - bOpen
                    })
                    .map((exc) => {
                      const isSupplierExc = ['unknown_supplier', 'supplier_mismatch', 'bank_detail_change'].includes(exc.type)
                      const isOpen = exc.status !== 'resolved' && exc.status !== 'rejected'
                      return (
                        <div
                          key={exc.id}
                          data-testid="review-exception-card"
                          className={`rounded-lg border p-3 ${isSupplierExc && isOpen ? 'border-red-400 bg-red-50' : isOpen ? 'border-amber-300 bg-amber-50' : 'border-slate-200 bg-slate-50'}`}
                        >
                          <div className="flex flex-wrap items-center gap-2 text-xs">
                            <span className={`font-semibold uppercase px-2 py-0.5 rounded ${isSupplierExc ? 'bg-red-600 text-white' : 'bg-slate-700 text-white'}`}>
                              {exc.type.replace(/_/g, ' ')}
                            </span>
                            <span className={`px-2 py-0.5 rounded ${isOpen ? 'bg-red-50 text-red-700' : 'bg-emerald-50 text-emerald-800'}`}>
                              {exc.status}
                            </span>
                            {exc.assigned_role && (
                              <span className="px-2 py-0.5 rounded-lg bg-blue-50 text-blue-800">assigned: {exc.assigned_role}</span>
                            )}
                            <span className="ml-auto font-semibold text-red-700">Risk: {fmtMoney(exc.amount_at_risk)}</span>
                          </div>
                          <p className="mt-2 text-sm font-medium text-slate-900 whitespace-pre-wrap">{exc.reason}</p>
                          {exc.recommended_resolution && (
                            <p className="mt-1 text-xs text-slate-600">Recommended action: {exc.recommended_resolution}</p>
                          )}
                        </div>
                      )
                    })}
                </div>
              )}
            </div>

            <div className="card p-4">
              <h3 className="text-[15px] font-semibold text-slate-900 mb-3">Extracted fields</h3>
              <div className="space-y-1.5">
                {fieldList.map((f) => {
                  const low = isLowConf(f)
                  const isActive = f.field === activeField
                  return (
                    <div
                      key={f.field}
                      onClick={() => selectField(f.field)}
                      className={`flex items-center justify-between px-3 py-2 rounded cursor-pointer border text-sm transition ${
                        isActive ? 'border-blue-500 bg-blue-50' :
                        low ? 'border-amber-300 bg-amber-50' : 'border-slate-100 bg-white hover:bg-slate-50'
                      }`}
                    >
                      <div>
                        <div className="font-medium text-slate-800 first-letter:uppercase">{String(f.field).replace(/_/g, ' ').replace(/^po /, 'PO ').replace(/^sst /, 'SST ')}</div>
                        <div className="text-[11px] text-slate-500">
                          {(Number(f.confidence) * 100).toFixed(0)}% sure · {f.source === 'human' ? 'confirmed by you' : f.source === 'rule' ? 'derived' : String(f.source).startsWith('ocr') ? 'read from scan' : f.source === 'pdf_text' ? 'read from PDF' : f.source} {low ? '· check this' : ''}
                        </div>
                      </div>
                      <div className="font-semibold text-slate-800 ml-2 truncate max-w-[55%]">{f.value}</div>
                    </div>
                  )
                })}
              </div>

              {activeField && (
                <div className="mt-4 border-t pt-3 text-[11px] text-slate-500">
                  Editing <span className="font-semibold text-slate-700">{activeField.replace(/_/g, ' ')}</span>. Change the value to correct it, or press Save &amp; Next to confirm it as is.
                </div>
              )}
              {activeField && (
                <div className="mt-2 flex gap-2">
                  <input
                    value={editVal}
                    disabled={!!busy}
                    onChange={(e) => setEditVal(e.target.value)}
                    className="flex-1 border border-slate-300 rounded-lg px-3 py-1.5 text-sm disabled:bg-slate-100"
                    placeholder="Correct value..."
                    aria-label={`Value for ${activeField}`}
                  />
                  <button onClick={acceptCurrentAndNext} disabled={!!busy} className="bg-slate-900 text-white text-xs px-3 py-1.5 rounded hover:bg-slate-900 disabled:opacity-60 disabled:cursor-wait">
                    {busy.startsWith('Saving') ? 'Saving…' : 'Save & Next (Enter)'}
                  </button>
                </div>
              )}
            </div>

            <CapturedData invoice={invoice} onOpenInvoice={setSelectedId} onError={setErr} onMessage={setMsg} />
          </div>
        </div>
      )}
    </div>
  )
}
