import { FormEvent, useState } from 'react'
import { api } from '../api'
import { rowState, useApi } from '../useApi'
import { Supplier } from '../types'

export default function Suppliers() {
  const list = useApi<Supplier[]>('/suppliers/', [])
  const suppliers = list.data
  const [name, setName] = useState('')
  const [taxId, setTaxId] = useState('')
  const [email, setEmail] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')

  const loadSuppliers = list.reload

  async function handleCreate(e: FormEvent) {
    e.preventDefault()
    setLoading(true)
    setError('')
    try {
      await api.post('/suppliers/', {
        display_name: name,
        tax_id: taxId || undefined,
        sst_number: taxId || undefined,
        contact_email: email || undefined,
      })
      setName('')
      setTaxId('')
      setEmail('')
      await loadSuppliers()
    } catch (e: any) {
      setError(e.message)
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="space-y-6">
      {error && (
        <div className="p-3 bg-red-50 text-red-700 rounded-lg text-sm">{error}</div>
      )}

      <div className="card p-5">
        <h2 className="text-[15px] font-semibold text-slate-900 mb-4">
          Add a supplier
        </h2>
        <form onSubmit={handleCreate} className="grid grid-cols-1 md:grid-cols-4 gap-3">
          <input
            placeholder="Supplier Name *"
            value={name}
            onChange={(e) => setName(e.target.value)}
            required
            className="border border-slate-300 rounded-lg px-3 py-2 text-sm"
          />
          <input
            placeholder="Tax ID"
            value={taxId}
            onChange={(e) => setTaxId(e.target.value)}
            className="border border-slate-300 rounded-lg px-3 py-2 text-sm"
          />
          <input
            placeholder="Contact Email"
            type="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            className="border border-slate-300 rounded-lg px-3 py-2 text-sm"
          />
          <button
            type="submit"
            disabled={loading}
            className="bg-slate-900 text-white rounded-lg px-4 py-2 text-sm hover:bg-slate-800 disabled:opacity-50"
          >
            {loading ? 'Saving...' : 'Add Supplier'}
          </button>
        </form>
      </div>

      <div className="card overflow-hidden">
        <table className="w-full text-sm">
          <thead className="bg-slate-50 text-slate-600">
            <tr>
              <th className="text-left px-4 py-3 font-medium">Name</th>
              <th className="text-left px-4 py-3 font-medium">Tax ID</th>
              <th className="text-left px-4 py-3 font-medium">Email</th>
              <th className="text-left px-4 py-3 font-medium">Status</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-200">
            {rowState(list.loading, list.error, suppliers.length === 0, 'No suppliers yet. Add one above, or import them on the Integrations page.') ? (
              <tr>
                <td colSpan={4} role="status" className="px-4 py-6 text-center text-slate-500">
                  {rowState(list.loading, list.error, suppliers.length === 0, 'No suppliers yet. Add one above, or import them on the Integrations page.')}
                </td>
              </tr>
            ) : (
              suppliers.map((s) => (
                <tr key={s.id} className="hover:bg-slate-50">
                  <td className="px-4 py-3 font-medium text-slate-800">
                    {s.display_name}
                  </td>
                  <td className="px-4 py-3 text-slate-600">{s.tax_id || '-'}</td>
                  <td className="px-4 py-3 text-slate-600">
                    {s.contact_email || '-'}
                  </td>
                  <td className="px-4 py-3">
                    <span className="inline-block px-2 py-0.5 rounded-lg text-xs bg-emerald-50 text-emerald-800">
                      Active
                    </span>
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
