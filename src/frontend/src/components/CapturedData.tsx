import { useEffect, useState } from 'react'
import { api } from '../api'
import { Invoice, InvoiceEntity } from '../types'

// Everything else read from the invoice, search across invoices, CSV export, and custom fields.
// Split out of Review.tsx: it has its own state and does not affect the payment decision.
interface Props {
  invoice: Invoice
  onOpenInvoice: (id: string) => void
  onError: (msg: string) => void
  onMessage: (msg: string) => void
}

export default function CapturedData({ invoice, onOpenInvoice, onError, onMessage }: Props) {
  const setErr = onError
  const setMsg = onMessage
  const setSelectedId = onOpenInvoice
  const [entityFilter, setEntityFilter] = useState('')
  const [entityTypeFilter, setEntityTypeFilter] = useState('all')
  const [orgSearchResults, setOrgSearchResults] = useState<any[] | null>(null)
  const [customFields, setCustomFields] = useState<any[]>([])
  const [cfName, setCfName] = useState('')
  const [cfSynonyms, setCfSynonyms] = useState('')
  const [cfType, setCfType] = useState('text')
  const [showAllEntities, setShowAllEntities] = useState(false)

  useEffect(() => { api.get<any[]>('/custom-fields').then(setCustomFields).catch(() => {}) }, [])

  const allExtraEntities: InvoiceEntity[] = ((invoice?.extra_fields || invoice?.entities || []) as InvoiceEntity[])
    .filter((e) => !String(e.entity_type || '').startsWith('core_'))
  const entityTypes = Array.from(new Set(allExtraEntities.map((e) => e.entity_type))).sort()
  const filteredEntities = allExtraEntities.filter((e) => {
    if (entityTypeFilter !== 'all' && e.entity_type !== entityTypeFilter) return false
    if (!entityFilter.trim()) return true
    const q = entityFilter.trim().toLowerCase()
    return (e.label || '').toLowerCase().includes(q) || String(e.value).toLowerCase().includes(q) || String(e.normalized_value || '').toLowerCase().includes(q)
  })
  const displayedEntities = showAllEntities ? filteredEntities : filteredEntities.slice(0, 100)

  async function downloadCaptureCsv() {
    if (!invoice) return
    try {
      const res = await fetch(`/api/v1/invoices/${invoice.id}/export?format=csv`, {
        headers: { Authorization: `Bearer ${localStorage.getItem('techbit_token')}` },
      })
      if (!res.ok) throw new Error(`Export failed (${res.status})`)
      const blob = await res.blob()
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = `invoice_${invoice.invoice_number}_captured.csv`
      a.click()
      URL.revokeObjectURL(url)
    } catch (e: any) {
      setErr(e.message)
    }
  }

  async function runOrgSearch() {
    if (!entityFilter.trim()) { setOrgSearchResults(null); return }
    try {
      const r = await api.get<any>(`/entities/search?q=${encodeURIComponent(entityFilter.trim())}&limit=50`)
      setOrgSearchResults(r.results || [])
    } catch (e: any) {
      setErr(e.message)
    }
  }

  async function addCustomField() {
    if (!cfName.trim()) return
    try {
      const syns = cfSynonyms.split(/[,;]/).map((s) => s.trim()).filter(Boolean)
      await api.post('/custom-fields', { name: cfName.trim(), synonyms: syns, field_type: cfType })
      const list = await api.get<any[]>('/custom-fields')
      setCustomFields(list)
      setCfName(''); setCfSynonyms('')
      setMsg('Custom field saved — it will be extracted on newly processed invoices (no code change).')
    } catch (e: any) {
      setErr(e.message)
    }
  }

  async function removeCustomField(id: string) {
    try {
      await api.del(`/custom-fields/${id}`)
      setCustomFields(await api.get<any[]>('/custom-fields'))
    } catch (e: any) {
      setErr(e.message)
    }
  }


  return (
            <details className="card p-4 group">
              <summary className="cursor-pointer text-[15px] font-semibold text-slate-900">Captured data &amp; custom fields <span className="font-normal text-slate-500">(search, export, define new fields)</span></summary>
              <div className="mt-3 space-y-4">
            {/* Capture-everything extra fields, tables & custom fields */}
            <div className="card p-4" data-testid="review-extra-entities">
              <div className="flex flex-wrap items-center justify-between gap-2 mb-2">
                <h3 className="text-[15px] font-semibold text-slate-900">
                  Other captured fields ({allExtraEntities.length})
                </h3>
                <div className="flex items-center gap-2">
                  <span className="text-[11px] px-2 py-0.5 rounded-lg bg-indigo-50 text-indigo-800 border border-indigo-200" data-testid="review-tax-jurisdiction">
                    Tax regime: {invoice.tax_country || 'not verified'} ({invoice.jurisdiction_confidence || '-'})
                  </span>
                  <button onClick={downloadCaptureCsv} className="text-xs bg-slate-900 text-white px-2.5 py-1 rounded hover:bg-slate-800" data-testid="export-entities-csv">
                    Export CSV
                  </button>
                </div>
              </div>
              <div className="flex flex-wrap gap-2 mb-3">
                <input
                  value={entityFilter}
                  onChange={(e) => { setEntityFilter(e.target.value); setOrgSearchResults(null) }}
                  onKeyDown={(e) => { if (e.key === 'Enter') runOrgSearch() }}
                  placeholder="Filter captured values/labels, or press Enter to search all invoices..."
                  className="flex-1 min-w-[200px] border border-slate-300 rounded-lg px-2.5 py-1 text-xs"
                  data-testid="extra-entities-filter"
                />
                <select value={entityTypeFilter} onChange={(e) => setEntityTypeFilter(e.target.value)} className="border border-slate-300 rounded-lg px-2 py-1 text-xs">
                  <option value="all">All types</option>
                  {entityTypes.map((t) => <option key={t} value={t}>{t}</option>)}
                </select>
              </div>

              {filteredEntities.length === 0 ? (
                <div className="text-xs text-slate-500">No extra entities match the filter.</div>
              ) : (
                <div className="max-h-72 overflow-y-auto border border-slate-100 rounded divide-y divide-slate-100">
                  {displayedEntities.map((e) => (
                    <div key={e.id} className="px-2.5 py-1.5 text-xs flex items-start justify-between gap-2 hover:bg-slate-50">
                      <div className="min-w-0 flex-1">
                        <div className="font-medium text-slate-700 truncate">{e.label || '(value)'}</div>
                        <div className="text-[10px] text-slate-400">{e.entity_type} · p.{e.page} · conf {Number(e.confidence ?? 0).toFixed(2)}</div>
                      </div>
                      <div className="text-slate-900 font-semibold text-right break-all max-w-[50%]">{e.value}</div>
                    </div>
                  ))}
                </div>
              )}
              {filteredEntities.length > 100 && (
                <button onClick={() => setShowAllEntities(!showAllEntities)} className="mt-2 text-xs text-blue-700 hover:underline">
                  {showAllEntities ? 'Show first 100 only' : `Show all ${filteredEntities.length} entities`}
                </button>
              )}

              {orgSearchResults !== null && (
                <div className="mt-3 border-t pt-2">
                  <div className="text-xs font-semibold text-slate-700 mb-1">Org-wide search matches ({orgSearchResults.length})</div>
                  {orgSearchResults.length === 0 ? (
                    <div className="text-xs text-slate-500">No matches in extracted entities across invoices.</div>
                  ) : (
                    <div className="max-h-40 overflow-y-auto space-y-1">
                      {orgSearchResults.map((r) => (
                        <div key={r.id} onClick={() => setSelectedId(r.invoice_id)} className="text-xs cursor-pointer hover:bg-blue-50 px-2 py-1 rounded flex justify-between gap-2">
                          <span className="text-blue-800 font-medium">{r.invoice_number}</span>
                          <span className="text-slate-500">{r.label}</span>
                          <span className="font-semibold truncate max-w-[40%]">{r.value}</span>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </div>

            {/* Admin custom-field manager */}
            <div className="card p-4" data-testid="custom-fields-panel">
              <h3 className="text-[15px] font-semibold text-slate-900 mb-2">Custom fields</h3>
              {customFields.length > 0 && (
                <div className="space-y-1 mb-3">
                  {customFields.map((c) => (
                    <div key={c.id} className="flex items-center justify-between text-xs bg-slate-50 border border-slate-100 rounded-lg px-2.5 py-1.5">
                      <div>
                        <span className="font-semibold text-slate-700">{c.name}</span>{' '}
                        <span className="text-slate-500">({c.field_type}) — synonyms: {(c.synonyms || []).join(', ') || '—'}</span>
                      </div>
                      <button onClick={() => removeCustomField(c.id)} className="text-red-600 hover:underline ml-2">Remove</button>
                    </div>
                  ))}
                </div>
              )}
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                <input value={cfName} onChange={(e) => setCfName(e.target.value)} placeholder="Field name (e.g. Delivery Note No)" className="border border-slate-300 rounded-lg px-2 py-1 text-xs sm:col-span-2" />
                <select value={cfType} onChange={(e) => setCfType(e.target.value)} className="border border-slate-300 rounded-lg px-2 py-1 text-xs">
                  <option value="text">text</option>
                  <option value="number">number</option>
                  <option value="money">money</option>
                  <option value="date">date</option>
                  <option value="email">email</option>
                </select>
              </div>
              <div className="mt-2 flex gap-2">
                <input value={cfSynonyms} onChange={(e) => setCfSynonyms(e.target.value)} placeholder="Synonyms in any language, comma-separated (e.g. 送货单号, Lieferschein-Nr)" className="flex-1 border border-slate-300 rounded-lg px-2 py-1 text-xs" />
                <button onClick={addCustomField} className="bg-slate-900 text-white text-xs px-3 py-1 rounded hover:bg-slate-900" data-testid="add-custom-field-btn">Add Field</button>
              </div>
            </div>
              </div>
            </details>
  )
}
