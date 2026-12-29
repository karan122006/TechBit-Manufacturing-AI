import { DragEvent, useEffect, useRef, useState } from 'react'
import { toast } from 'sonner'
import { api } from '../api'
import Icon from '../Icon'
import { Invoice, PurchaseOrder, fmtMoney } from '../types'
import StatusBadge from '../components/StatusBadge'
import { PageKey } from '../Layout'
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Alert } from '@/components/ui/alert'
import { checkFiles } from '@/lib/files'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'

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
  paid: 'Paid',
  rejected: 'Rejected',
}

export default function Invoices({ filter = 'all', onNavigate, onOpenReview }: InvoicesProps) {
  const [invoices, setInvoices] = useState<Invoice[]>([])
  const [pos, setPos] = useState<PurchaseOrder[]>([])
  const [activeFilter, setActiveFilter] = useState(filter || 'all')
  const [files, setFiles] = useState<File[]>([])
  const [error, setError] = useState('')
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
    try {
      const form = new FormData()
      for (const f of toUpload) form.append('files', f)
      const r = await api.postForm<{ job_id: string; queued: number }>('/documents/batch-upload', form)
      setJob(null)
      setFiles([])
      toast.info(`Reading ${r.queued} invoice(s)`, { description: 'This runs in the background. Waiting for results.' })
      pollJob(r.job_id)
    } catch (e: any) {
      toast.error('That did not work', { description: e.message })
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
          const tell = data.failed_files ? toast.error : toast.success
          tell(`Batch complete: ${data.done_files} processed, ${data.failed_files} failed.`)
          await loadData()
        }
      } catch {
        clearInterval(interval)
        setUploading(false)
      }
    }, 2000)
  }

  function addFiles(list: FileList | null) {
    const { good, bad } = checkFiles(Array.from(list || []), ['.pdf', '.png', '.jpg', '.jpeg'])
    if (bad.length) toast.error(`${bad.length} file(s) not added`, { description: bad.join(' ') })
    setFiles((prev) => [...prev, ...good].slice(0, 50))
  }

  function handleDrop(e: DragEvent<HTMLDivElement>) {
    e.preventDefault()
    setDragOver(false)
    addFiles(e.dataTransfer.files)
  }

  async function runProcess(id: string) {
    try {
      const r = await api.post<any>(`/invoices/${id}/process`, {})
      if (r.status === 'extraction_review') {
        toast.warning('Some values need your check first')
        onOpenReview(id)
      } else if (r.status === 'exception') {
        toast.warning('Match found discrepancies', { description: `RM ${r.match?.amount_at_risk} held until someone decides.` })
      } else {
        toast.success('Invoice matched clean', { description: 'Ready to approve.' })
      }
      await loadData()
    } catch (e: any) {
      toast.error('That did not work', { description: e.message })
    }
  }

  async function runApprove(id: string) {
    try {
      await api.post(`/invoices/${id}/approve`, {})
      toast.success('Invoice approved')
      await loadData()
    } catch (e: any) {
      toast.error('That did not work', { description: e.message })
    }
  }

  async function runPay(inv: Invoice) {
    const left = Number(inv.remaining_amount ?? inv.total ?? 0)
    const amt = Number(payInputs[inv.id] || left)
    if (!(amt > 0) || amt > left) {
      toast.error('Check the amount', { description: `Enter more than 0 and no more than ${fmtMoney(left)}, what is left on ${inv.invoice_number}.` })
      return
    }
    try {
      await api.post(`/payments?invoice_id=${inv.id}&amount=${amt}`, {})
      toast.success(`Recorded payment of RM ${amt}`, { description: 'Tracking only, no bank transfer.' })
      await loadData()
    } catch (e: any) {
      toast.error('That did not work', { description: e.message })
    }
  }

  return (
    <div className="space-y-5">
      {error && <Alert variant="destructive">{error}</Alert>}

      {/* Drag & Drop Batch Upload */}
      <Card data-tour="invoices" className="p-5">
        <div className="flex items-center justify-between mb-2">
          <h2 className="text-[15px] font-semibold text-slate-900">Upload invoices</h2>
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
            onChange={(e) => { addFiles(e.target.files); e.target.value = '' }}
          />
        </div>

        {files.length > 0 && (
          <div className="mt-3 flex items-center justify-between">
            <span className="text-xs text-slate-600">{files.length} file(s) selected</span>
            <Button size="sm"
              onClick={() => startBatchUpload(files)}
              disabled={uploading}
            >
              {uploading ? 'Uploading...' : `Upload & Process ${files.length} Invoice(s)`}
            </Button>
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
      </Card>

      {/* Filter tabs */}
      <Tabs value={activeFilter} onValueChange={setActiveFilter}>
        <TabsList aria-label="Filter invoices" className="h-auto flex-wrap justify-start">
          {Object.entries(FILTER_LABELS).map(([k, label]) => <TabsTrigger key={k} value={k}>{label}</TabsTrigger>)}
        </TabsList>
      </Tabs>

      {/* Invoice Register */}
      <Card className="overflow-hidden">
        <Table>
          <TableHeader className="bg-slate-50 text-slate-600 text-xs">
            <TableRow>
              <TableHead className="px-4 py-3">Invoice</TableHead>
              <TableHead className="px-4 py-3">Total</TableHead>
              <TableHead className="px-4 py-3">Status</TableHead>
              <TableHead className="px-4 py-3">Confidence</TableHead>
              <TableHead className="px-4 py-3">Actions</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {invoices.length === 0 ? (
              <TableRow>
                <TableCell colSpan={5} className="px-4 py-8 text-center text-slate-500">
                  No invoices match this filter.
                </TableCell>
              </TableRow>
            ) : (
              invoices.map((inv) => (
                <TableRow key={inv.id}>
                  <TableCell className="px-4 py-3 font-medium text-slate-800">{inv.invoice_number}</TableCell>
                  <TableCell className="px-4 py-3 text-slate-700">{fmtMoney(inv.total)}</TableCell>
                  <TableCell className="px-4 py-3">
                    <StatusBadge status={inv.status} />
                  </TableCell>
                  <TableCell className="px-4 py-3 text-slate-600 text-xs">
                    {inv.doc_confidence != null ? `${(Number(inv.doc_confidence) * 100).toFixed(0)}%` : '-'}
                  </TableCell>
                  <TableCell className="px-4 py-3 space-x-1.5 whitespace-nowrap">
                    <Button variant="outline" size="sm" onClick={() => onOpenReview(inv.id)}><Icon name="eye" />
                      Review
                    </Button>
                    {(inv.status === 'received' || inv.status === 'extraction_review' || inv.status === 'exception') && (
                      <Button variant="info" size="sm" onClick={() => runProcess(inv.id)}><Icon name="scale" />
                        Match
                      </Button>
                    )}
                    {inv.status === 'exception' && (
                      <Button variant="warning" size="sm" onClick={() => onNavigate('exceptions', 'open')}><Icon name="alert" />
                        Exceptions
                      </Button>
                    )}
                    {(inv.status === 'awaiting_approval' || inv.status === 'exception') && (
                      <Button variant="success" size="sm" onClick={() => runApprove(inv.id)}><Icon name="tick" />
                        Approve
                      </Button>
                    )}
                    {(inv.status === 'approved' || inv.status === 'partially_paid') && (
                      <span className="inline-flex items-center gap-1 ml-1">
                        <Input
                          type="number"
                          step="0.01"
                          placeholder={String(inv.remaining_amount || inv.total || '')}
                          value={payInputs[inv.id] || ''}
                          onChange={(e) => setPayInputs((p) => ({ ...p, [inv.id]: e.target.value }))}
                          className="w-28 text-xs"
                        />
                        <Button size="sm" onClick={() => runPay(inv)}><Icon name="wallet" />
                          Pay
                        </Button>
                      </span>
                    )}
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
