import { useRef, useState } from 'react'
import { api } from '../api'

export default function Integrations() {
  const [msg, setMsg] = useState('')
  const [deadlineResult, setDeadlineResult] = useState<any>(null)
  const [imported, setImported] = useState<{ what: string; file: string; r: any } | null>(null)
  const supplierFileRef = useRef<HTMLInputElement>(null)
  const poFileRef = useRef<HTMLInputElement>(null)

  function authHeaders(): Record<string, string> {
    const t = localStorage.getItem('techbit_token')
    return t ? { Authorization: `Bearer ${t}` } : {}
  }

  async function downloadExport(path: string, filename: string) {
    try {
      const res = await fetch(`/api/v1${path}`, { headers: authHeaders() })
      if (!res.ok) {
        const err = await res.json().catch(() => ({ detail: 'Download failed' }))
        throw new Error(err.detail || `HTTP ${res.status}`)
      }
      const blob = await res.blob()
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = filename
      document.body.appendChild(a)
      a.click()
      a.remove()
      URL.revokeObjectURL(url)
      setMsg(`Downloaded ${filename}`)
    } catch (e: any) {
      setMsg(`Error: ${e.message}`)
    }
  }

  async function uploadImport(path: string, file: File) {
    setMsg('')
    setImported(null)
    try {
      const form = new FormData()
      form.append('file', file)
      const res = await api.postForm(path, form)
      const what = path.endsWith('suppliers') ? 'Suppliers' : path.endsWith('purchase-orders') ? 'Purchase orders' : 'Goods receipts'
      setImported({ what, file: file.name, r: res })
    } catch (e: any) {
      setMsg(`Import error: ${e.message}`)
    }
  }

  function importSummary(r: any): string {
    const parts: string[] = []
    if (r.created !== undefined) parts.push(`${r.created} added`, `${r.updated} updated`)
    if (r.pos_created !== undefined) parts.push(`${r.pos_created} purchase orders added`)
    if (r.grns_created !== undefined) parts.push(`${r.grns_created} goods receipts added`)
    if (r.skipped_existing) parts.push(`${r.skipped_existing} already here, skipped`)
    return parts.join(' · ')
  }

  async function runDeadlines() {
    try {
      const r = await api.post('/payment-deadlines/check', {})
      setDeadlineResult(r)
      setMsg('Payment deadline check completed.')
    } catch (e: any) {
      setMsg(e.message)
    }
  }

  async function runBackup() {
    try {
      const r = await api.post('/admin/backup', {})
      setMsg(`Database backup saved to: ${r.backup_path} (${r.size_bytes} bytes)`)
    } catch (e: any) {
      setMsg(e.message)
    }
  }

  return (
    <div className="space-y-6">
      {msg && (
        <div className="p-3 bg-blue-50 border border-blue-200 text-blue-800 rounded-lg text-sm break-words">
          {msg}
        </div>
      )}

      {imported && (
        <section className="card p-5" aria-live="polite" aria-labelledby="import-result-h">
          <h2 id="import-result-h" className="text-[15px] font-semibold text-slate-900">{imported.what} from {imported.file}</h2>
          <p className="mt-1 text-sm text-slate-700">{importSummary(imported.r)}</p>
          {imported.r.columns_recognised && (
            <p className="mt-3 text-xs text-slate-600">
              Read columns: {Object.entries(imported.r.columns_recognised).map(([f, h]) => `${h} → ${f.replace(/_/g, ' ')}`).join(', ')}
              {imported.r.header_row > 1 && ` (header found on row ${imported.r.header_row})`}
            </p>
          )}
          {imported.r.columns_ignored?.length > 0 && (
            <p className="mt-1 text-xs text-slate-500">Not used: {imported.r.columns_ignored.join(', ')}</p>
          )}
          {imported.r.errors?.length > 0 && (
            <div className="mt-3">
              <p className="text-sm font-medium text-amber-800">{imported.r.errors.length} {imported.r.errors.length === 1 ? 'row needs' : 'rows need'} fixing in the file:</p>
              <ul className="mt-1 list-disc pl-5 text-sm text-slate-700 space-y-0.5">
                {imported.r.errors.slice(0, 20).map((e: string, i: number) => <li key={i}>{e}</li>)}
              </ul>
            </div>
          )}
        </section>
      )}

      {/* Excel / CSV Import */}
      <div className="card p-5">
        <h2 className="text-[15px] font-semibold text-slate-900 mb-3">Import from Excel or CSV</h2>
        <p className="text-xs text-slate-500 mb-4">
          Upload an export from AutoCount, SQL Account or your own spreadsheet. Column names are recognised
          automatically, and importing the same file twice adds nothing twice.
        </p>
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          <div className="border border-slate-200 rounded-lg p-4">
            <div className="text-sm font-medium mb-2">Suppliers Import</div>
            <input
              type="file"
              accept=".csv,.xlsx"
              ref={supplierFileRef}
              onChange={(e) => {
                const f = e.target.files?.[0]
                if (f) uploadImport('/integrations/import/suppliers', f)
              }}
              className="text-xs"
            />
            <div className="text-xs text-slate-500 mt-2">
              AutoCount creditor listing, SQL Account supplier list, or columns like name, code, tax ID, email
            </div>
          </div>

          <div className="border border-slate-200 rounded-lg p-4">
            <div className="text-sm font-medium mb-2">Purchase Orders Import</div>
            <input
              type="file"
              accept=".csv,.xlsx"
              ref={poFileRef}
              onChange={(e) => {
                const f = e.target.files?.[0]
                if (f) uploadImport('/integrations/import/purchase-orders', f)
              }}
              className="text-xs"
            />
            <div className="text-xs text-slate-500 mt-2">
              One row per PO line: PO number, supplier code or name, date, item code, quantity, unit price
            </div>
          </div>

          <div className="border border-slate-200 rounded-lg p-4 md:col-span-2">
            <div className="text-sm font-medium mb-2">Goods Receipts Import</div>
            <input
              type="file"
              accept=".csv,.xlsx"
              onChange={(e) => {
                const f = e.target.files?.[0]
                if (f) uploadImport('/integrations/import/goods-receipts', f)
              }}
              className="text-xs"
            />
            <div className="text-xs text-slate-500 mt-2">
              One row per line: GRN number, PO number, item code or line number, quantity received, rejected (admin or controller)
            </div>
          </div>
        </div>
      </div>

      {/* Standard Export */}
      <div className="card p-5">
        <h2 className="text-[15px] font-semibold text-slate-900 mb-3">Export registers</h2>
        <div className="flex flex-wrap gap-2">
          <button onClick={() => downloadExport('/integrations/export/suppliers?fmt=xlsx', 'suppliers.xlsx')} className="text-xs bg-slate-900 text-white px-3 py-1.5 rounded-lg">Suppliers (.xlsx)</button>
          <button onClick={() => downloadExport('/integrations/export/purchase-orders?fmt=xlsx', 'purchase_orders.xlsx')} className="text-xs bg-slate-900 text-white px-3 py-1.5 rounded-lg">POs (.xlsx)</button>
          <button onClick={() => downloadExport('/integrations/export/invoices?fmt=xlsx', 'invoices.xlsx')} className="text-xs bg-slate-900 text-white px-3 py-1.5 rounded-lg">Invoices (.xlsx)</button>
          <button onClick={() => downloadExport('/integrations/export/invoices?fmt=csv', 'invoices.csv')} className="text-xs bg-slate-600 text-white px-3 py-1.5 rounded-lg">Invoices (.csv)</button>
        </div>
      </div>

      {/* Accounting System Connectors */}
      <div className="card p-5">
        <h2 className="text-[15px] font-semibold text-slate-900 mb-3">Accounting software files</h2>
        <p className="text-xs text-slate-500 mb-3">
          Download ready-to-import files for your existing accounting package.
        </p>
        <div className="flex flex-wrap gap-2">
          <button onClick={() => downloadExport('/integrations/export/tally/vouchers-xml', 'tally_purchase_vouchers.xml')} className="text-xs bg-slate-900 text-white px-3 py-1.5 rounded-lg">Tally Purchase Vouchers (XML)</button>
          <button onClick={() => downloadExport('/integrations/export/autocount/purchase-invoices', 'autocount_pi.csv')} className="text-xs bg-slate-900 text-white px-3 py-1.5 rounded-lg">AutoCount Purchase Invoices (CSV)</button>
          <button onClick={() => downloadExport('/integrations/export/sqlaccount/purchase-invoices', 'sqlaccount_pi.csv')} className="text-xs bg-slate-900 text-white px-3 py-1.5 rounded-lg">SQL Account Purchase Invoices (CSV)</button>
        </div>
      </div>

      {/* Payment Deadline Rules & Backup */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        <div className="card p-5">
          <h2 className="text-[15px] font-semibold text-slate-900 mb-3">Payment deadline rules (Malaysia)</h2>
          <button onClick={runDeadlines} className="text-xs bg-slate-900 text-white px-4 py-2 rounded-lg">Run deadline check</button>
          {deadlineResult && (
            <div className="mt-3 text-xs space-y-1">
              <div>Overdue invoices: <strong>{deadlineResult.overdue_count}</strong></div>
              <div>Payment terms deviations (&gt;60 days): <strong>{deadlineResult.terms_deviations.length}</strong></div>
              <div>Exceptions created: <strong>{deadlineResult.exceptions_created}</strong></div>
              <div className="pt-2">Ageing summary:</div>
              {Object.entries(deadlineResult.ageing_summary).map(([k, v]) => (
                <div key={k} className="ml-3">{k} days: RM {Number(v).toLocaleString()}</div>
              ))}
            </div>
          )}
        </div>

        <div className="card p-5">
          <h2 className="text-[15px] font-semibold text-slate-900 mb-3">Database backup</h2>
          <p className="text-xs text-slate-500 mb-3">Creates a consistent SQLite backup inside workspace/backups/.</p>
          <button onClick={runBackup} className="text-xs bg-slate-900 text-white px-4 py-2 rounded-lg">Create backup</button>
        </div>
      </div>
    </div>
  )
}
