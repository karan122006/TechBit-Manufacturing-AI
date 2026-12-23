import { useRef, useState } from 'react'
import { api } from '../api'

export default function Integrations() {
  const [msg, setMsg] = useState('')
  const [deadlineResult, setDeadlineResult] = useState<any>(null)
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
    try {
      const form = new FormData()
      form.append('file', file)
      const res = await api.postForm(path, form)
      setMsg(`Import complete: ${JSON.stringify(res)}`)
    } catch (e: any) {
      setMsg(`Import error: ${e.message}`)
    }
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
        <div className="p-3 bg-blue-50 border border-blue-200 text-blue-800 rounded text-sm break-words">
          {msg}
        </div>
      )}

      {/* Excel / CSV Import */}
      <div className="bg-white rounded-lg border border-slate-200 p-5">
        <h2 className="text-sm font-semibold text-slate-800 mb-3">Import from Excel / CSV</h2>
        <p className="text-xs text-slate-500 mb-4">
          Import master data from your existing accounting software exports — no retyping needed.
        </p>
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          <div className="border border-slate-200 rounded p-4">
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
              Columns: name, tax_id, contact_email
            </div>
          </div>

          <div className="border border-slate-200 rounded p-4">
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
              Columns: po_number, supplier_name, ordered_at, description, qty_ordered, uom, unit_price
            </div>
          </div>

          <div className="border border-slate-200 rounded p-4 md:col-span-2">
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
              Columns: grn_number, po_number, received_at, qty_received, [qty_accepted], [qty_rejected], [uom] (admin/controller only)
            </div>
          </div>
        </div>
      </div>

      {/* Standard Export */}
      <div className="bg-white rounded-lg border border-slate-200 p-5">
        <h2 className="text-sm font-semibold text-slate-800 mb-3">Export Registers (CSV / Excel)</h2>
        <div className="flex flex-wrap gap-2">
          <button onClick={() => downloadExport('/integrations/export/suppliers?fmt=xlsx', 'suppliers.xlsx')} className="text-xs bg-slate-800 text-white px-3 py-1.5 rounded">Suppliers (.xlsx)</button>
          <button onClick={() => downloadExport('/integrations/export/purchase-orders?fmt=xlsx', 'purchase_orders.xlsx')} className="text-xs bg-slate-800 text-white px-3 py-1.5 rounded">POs (.xlsx)</button>
          <button onClick={() => downloadExport('/integrations/export/invoices?fmt=xlsx', 'invoices.xlsx')} className="text-xs bg-slate-800 text-white px-3 py-1.5 rounded">Invoices (.xlsx)</button>
          <button onClick={() => downloadExport('/integrations/export/invoices?fmt=csv', 'invoices.csv')} className="text-xs bg-slate-600 text-white px-3 py-1.5 rounded">Invoices (.csv)</button>
        </div>
      </div>

      {/* Accounting System Connectors */}
      <div className="bg-white rounded-lg border border-slate-200 p-5">
        <h2 className="text-sm font-semibold text-slate-800 mb-3">Accounting Software Sync</h2>
        <p className="text-xs text-slate-500 mb-3">
          Download ready-to-import files for your existing accounting package.
        </p>
        <div className="flex flex-wrap gap-2">
          <button onClick={() => downloadExport('/integrations/export/tally/vouchers-xml', 'tally_purchase_vouchers.xml')} className="text-xs bg-blue-700 text-white px-3 py-1.5 rounded">Tally Purchase Vouchers (XML)</button>
          <button onClick={() => downloadExport('/integrations/export/autocount/purchase-invoices', 'autocount_pi.csv')} className="text-xs bg-blue-700 text-white px-3 py-1.5 rounded">AutoCount Purchase Invoices (CSV)</button>
          <button onClick={() => downloadExport('/integrations/export/sqlaccount/purchase-invoices', 'sqlaccount_pi.csv')} className="text-xs bg-blue-700 text-white px-3 py-1.5 rounded">SQL Account Purchase Invoices (CSV)</button>
        </div>
      </div>

      {/* Payment Deadline Rules & Backup */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        <div className="bg-white rounded-lg border border-slate-200 p-5">
          <h2 className="text-sm font-semibold text-slate-800 mb-3">Payment Deadline Rules (Malaysia)</h2>
          <button onClick={runDeadlines} className="text-xs bg-amber-600 text-white px-4 py-2 rounded">Run Payment Deadline Check</button>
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

        <div className="bg-white rounded-lg border border-slate-200 p-5">
          <h2 className="text-sm font-semibold text-slate-800 mb-3">Database Backup</h2>
          <p className="text-xs text-slate-500 mb-3">Creates a consistent SQLite backup inside workspace/backups/.</p>
          <button onClick={runBackup} className="text-xs bg-green-700 text-white px-4 py-2 rounded">Create Backup Now</button>
        </div>
      </div>
    </div>
  )
}
