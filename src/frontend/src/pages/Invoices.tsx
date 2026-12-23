import { DragEvent, FormEvent, useEffect, useRef, useState } from 'react'
import { api } from '../api'
import { Invoice, PurchaseOrder, fmtMoney } from '../types'
import { PageKey } from '../Layout'

interface InvoicesProps {
  filter?: string
  onNavigate: (page: PageKey, filter?: string) => void
  onOpenReview: (invoiceId: string) => void
}

const FILTER_LABELS: Record<string, string> = {
  all: 'All Invoices',
  payables: 'Unpaid Payables',
  overdue: 'Overdue',
  due_7: 'Due in 7 Days',
  due_30: 'Due in 30 Days',
  awaiting_approval: 'Awaiting Approval',
  approved: 'Approved to Pay',
  exception: 'With Exceptions',
}

export default function Invoices({ filter = 'all', onNavigate, onOpenReview }: InvoicesProps) {
  const [invoices, setInvoices] = useState<Invoice[]>([])
  const [pos, setPos] = useState<PurchaseOrder[]>([])
  const [activeFilter, setActiveFilter] = useState(filter || 'all')
  const [files, setFiles] = useState<File[]>([])
  const [poId, setPoId] = useState('')
  const [error, setError] = useState('')
  const [msg, setMsg] = useState('')
  const [uploading, setUploading] = useState(false)
  const [job, setJob] = useState<any>(null)
  const [dragOver, setDragOver] = useState(false)
  const [payInputs, setPayInputs] = useState<Record<string, string>>({})
  const fileInputRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    setActiveFilter(filter || 'all')
  }, [filter])

  useEffect(() => {
    loadData()
  }, [activeFilter])

  async function loadData() {
    try {
      const params = new URLSearchParams()
      if (activeFilter && activeFilter !== 'all') {
        if (activeFilter === 'due_7') params.append('due_within_days', '7')
        else if (activeFilter === 'due_30') params.append('due_within_days', '30')
        else if (activeFilter === 'payables' || activeFilter === 'overdue' || activeFilter === 'approved') {
          params.append('filter_mode', activeFilter)
        } else {
          params.append('status', activeFilter)
        }
      }
      const qs = params.toString()
      const [invList, poList] = await Promise.all([
        api.get<Invoice[]>(`/invoices${qs ? '?' + qs : ''}`),
        api.get<PurchaseOrder[]>('/purchase-orders/'),
      ])
      setInvoices(invList)
      setPos(poList)
    } catch (e: any) {
      setError(e.message)
    }
  }

  async function startBatchUpload(toUpload: File[]) {
    if (!toUpload.length) return
    setUploading(true)
    setError('')
    setMsg('')
    try {
      const form = new FormData()
      for (const f of toUpload) form.append('files', f)
      const r = await api.postForm<{ job_id: string; queued: number }>('/documents/batch-upload', form)
      setJob(null)
      setFiles([])
      setMsg(`Started processing ${r.queued} invoices in background...`)
      pollJob(r.job_id)
    } catch (e: any) {
      setError(e.message)
      setUploading(false)
    }
  }

  function pollJob(jobId: string) {
    const interval = setInterval(async () => {
      try {
        const data = await api.get(`/documents/batch-jobs/${jobId}`)
        setJob(data)
        if (data.status === 'completed') {
          clearInterval(interval)
          setUploading(false)
          setMsg(`Batch complete: ${data.done_files} processed, ${data.failed_files} failed.`)
          await loadData()
        }
      } catch {
        clearInterval(interval)
        setUploading(false)
      }
    }, 2000)
  }

  function handleDrop(e: DragEvent<HTMLDivElement>) {
    e.preventDefault()
    setDragOver(false)
    const dropped = Array.from(e.dataTransfer.files || [])
    setFiles((prev) => [...prev, ...dropped].slice(0, 50))
  }

  async function handleManualExtract(e: FormEvent) {
    e.preventDefault()
    if (!files.length) return
    await startBatchUpload(files)
  }

  async function runProcess(id: string) {
    setError('')
    setMsg('')
    try {
      const r = await api.post<any>(`/invoices/${id}/process`, {})
      if (r.status === 'extraction_review') {
        setMsg('Low-confidence fields need review first — opening review screen.')
        onOpenReview(id)
      } else if (r.status === 'exception') {
        setMsg(`Match found discrepancies — RM ${r.match?.amount_at_risk} held. Exception created.`)
      } else {
        setMsg('Invoice matched clean — ready for human approval.')
      }
      await loadData()
    } catch (e: any) {
      setError(e.message)
    }
  }

  async function runApprove(id: string) {
    setError('')
    setMsg('')
    try {
      await api.post(`/invoices/${id}/approve`, {})
      setMsg('Invoice approved by human.')
      await loadData()
    } catch (e: any) {
      setError(e.message)
    }
  }

  async function runPay(inv: Invoice) {
    const amt = parseFloat(payInputs[inv.id] || String(inv.remaining_amount || inv.total || 0))
    setError('')
    try {
      await api.post(`/payments?invoice_id=${inv.id}&amount=${amt}`, {})
      setMsg(`Recorded payment of RM ${amt} (tracking only — no bank transfer).`)
      await loadData()
    } catch (e: any) {
      setError(e.message)
    }
  }

  return (
    <div className="space-y-5">
      {error && <div className="p-3 bg-red-50 border border-red-200 text-red-700 rounded text-sm">{error}</div>}
      {msg && <div className="p-3 bg-blue-50 border border-blue-200 text-blue-800 rounded text-sm">{msg}</div>}

      {/* Drag & Drop Batch Upload */}
      <div className="bg-white rounded-lg border border-slate-200 p-5">
        <div className="flex items-center justify-between mb-2">
          <h2 className="text-sm font-semibold text-slate-800">Upload Invoices (Single or Batch of up to 50)</h2>
        </div>
        <div
          onDragOver={(e) => { e.preventDefault(); setDragOver(true) }}
          onDragLeave={() => setDragOver(false)}
          onDrop={handleDrop}
          onClick={() => fileInputRef.current?.click()}
          className={`border-2 border-dashed rounded-lg p-6 text-center cursor-pointer transition ${dragOver ? 'border-blue-500 bg-blue-50' : 'border-slate-300 hover:border-blue-400 bg-slate-50'}`}
        >
          <div className="text-sm font-medium text-slate-700">Drag & drop PDFs or photos here, or click to browse</div>
          <div className="text-xs text-slate-500 mt-1">Processes in background — you'll see live status per file.</div>
          <input
            ref={fileInputRef}
            type="file"
            multiple
            accept=".pdf,.png,.jpg,.jpeg"
            className="hidden"
            onChange={(e) => setFiles(Array.from(e.target.files || []).slice(0, 50))}
          />
        </div>

        {files.length > 0 && (
          <div className="mt-3 flex items-center justify-between">
            <span className="text-xs text-slate-600">{files.length} file(s) selected</span>
            <button
              onClick={() => startBatchUpload(files)}
              disabled={uploading}
              className="bg-blue-600 text-white px-4 py-1.5 rounded text-xs font-medium hover:bg-blue-700 disabled:opacity-50"
            >
              {uploading ? 'Uploading...' : `Upload & Process ${files.length} Invoice(s)`}
            </button>
          </div>
        )}

        {job && (
          <div className="mt-4 border-t border-slate-100 pt-3">
            <div className="flex items-center justify-between text-xs mb-2">
              <span className="font-medium text-slate-700">Batch Job ({job.status})</span>
              <span>{job.done_files} / {job.total_files} done{job.failed_files > 0 ? `, ${job.failed_files} failed` : ''}</span>
            </div>
            <div className="w-full bg-slate-200 rounded-full h-1.5 mb-3">
              <div
                className="bg-blue-600 h-1.5 rounded-full transition-all"
                style={{ width: `${job.total_files ? ((job.done_files + job.failed_files) / job.total_files) * 100 : 0}%` }}
              />
            </div>
            <div className="max-h-40 overflow-auto divide-y divide-slate-100 text-xs">
              {(job.items || []).map((it: any, i: number) => (
                <div key={i} className="py-1 flex justify-between">
                  <span className="text-slate-600 truncate mr-2">{it.filename}</span>
                  <span className={it.invoice_status === 'exception' ? 'text-red-600' : it.status === 'done' ? 'text-green-700' : 'text-slate-500'}>
                    {it.status === 'done' ? `Done (${it.invoice_status || 'received'})` : it.status}
                  </span>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>

      {/* Filter tabs */}
      <div className="flex flex-wrap gap-2">
        {Object.entries(FILTER_LABELS).map(([k, label]) => (
          <button
            key={k}
            onClick={() => setActiveFilter(k)}
            className={`text-xs px-3 py-1.5 rounded-full border ${activeFilter === k ? 'bg-slate-800 text-white border-slate-800' : 'bg-white text-slate-600 border-slate-200 hover:bg-slate-50'}`}
          >
            {label}
          </button>
        ))}
      </div>

      {/* Invoice Register */}
      <div className="bg-white rounded-lg border border-slate-200 overflow-hidden">
        <table className="w-full text-sm">
          <thead className="bg-slate-50 text-slate-600 text-xs">
            <tr>
              <th className="text-left px-4 py-3 font-medium">Invoice #</th>
              <th className="text-left px-4 py-3 font-medium">Total</th>
              <th className="text-left px-4 py-3 font-medium">Status</th>
              <th className="text-left px-4 py-3 font-medium">Confidence</th>
              <th className="text-left px-4 py-3 font-medium">Workflow Actions</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-200">
            {invoices.length === 0 ? (
              <tr>
                <td colSpan={5} className="px-4 py-8 text-center text-slate-500">
                  No invoices match this filter.
                </td>
              </tr>
            ) : (
              invoices.map((inv) => (
                <tr key={inv.id} className="hover:bg-slate-50">
                  <td className="px-4 py-3 font-medium text-slate-800">{inv.invoice_number}</td>
                  <td className="px-4 py-3 text-slate-700">{fmtMoney(inv.total)}</td>
                  <td className="px-4 py-3">
                    <span className={`inline-block px-2 py-0.5 rounded text-xs font-medium ${
                      inv.status === 'approved' || inv.status === 'paid' ? 'bg-green-100 text-green-800' :
                      inv.status === 'exception' || inv.status === 'rejected' ? 'bg-red-100 text-red-800' :
                      inv.status === 'extraction_review' ? 'bg-amber-100 text-amber-800' :
                      'bg-slate-100 text-slate-700'
                    }`}>
                      {inv.status.replace(/_/g, ' ')}
                    </span>
                  </td>
                  <td className="px-4 py-3 text-slate-600 text-xs">
                    {inv.doc_confidence != null ? `${(Number(inv.doc_confidence) * 100).toFixed(0)}%` : '-'}
                  </td>
                  <td className="px-4 py-3 space-x-1.5 whitespace-nowrap">
                    <button onClick={() => onOpenReview(inv.id)} className="text-xs bg-white border border-slate-300 text-slate-700 px-2.5 py-1 rounded hover:bg-slate-100">
                      Review
                    </button>
                    {(inv.status === 'received' || inv.status === 'extraction_review' || inv.status === 'exception') && (
                      <button onClick={() => runProcess(inv.id)} className="text-xs bg-blue-600 text-white px-2.5 py-1 rounded hover:bg-blue-700">
                        Match
                      </button>
                    )}
                    {inv.status === 'exception' && (
                      <button onClick={() => onNavigate('exceptions', 'open')} className="text-xs bg-amber-600 text-white px-2.5 py-1 rounded hover:bg-amber-700">
                        Exceptions
                      </button>
                    )}
                    {(inv.status === 'awaiting_approval' || inv.status === 'exception') && (
                      <button onClick={() => runApprove(inv.id)} className="text-xs bg-green-600 text-white px-2.5 py-1 rounded hover:bg-green-700">
                        Approve
                      </button>
                    )}
                    {(inv.status === 'approved' || inv.status === 'partially_paid') && (
                      <span className="inline-flex items-center gap-1 ml-1">
                        <input
                          type="number"
                          step="0.01"
                          placeholder={String(inv.remaining_amount || inv.total || '')}
                          value={payInputs[inv.id] || ''}
                          onChange={(e) => setPayInputs((p) => ({ ...p, [inv.id]: e.target.value }))}
                          className="w-24 border border-slate-300 rounded px-1.5 py-1 text-xs"
                        />
                        <button onClick={() => runPay(inv)} className="text-xs bg-slate-800 text-white px-2 py-1 rounded hover:bg-slate-900">
                          Pay
                        </button>
                      </span>
                    )}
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
