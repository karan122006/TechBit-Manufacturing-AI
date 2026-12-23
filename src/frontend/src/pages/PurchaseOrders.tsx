import { FormEvent, useEffect, useState } from 'react'
import { api } from '../api'
import { PurchaseOrder, Supplier } from '../types'

export default function PurchaseOrders() {
  const [pos, setPos] = useState<PurchaseOrder[]>([])
  const [suppliers, setSuppliers] = useState<Supplier[]>([])
  const [poNumber, setPoNumber] = useState('')
  const [supplierId, setSupplierId] = useState('')
  const [qty, setQty] = useState('1000')
  const [price, setPrice] = useState('10')
  const [description, setDescription] = useState('Automotive component')
  const [uom, setUom] = useState('pieces')
  const [error, setError] = useState('')

  useEffect(() => {
    loadData()
  }, [])

  async function loadData() {
    try {
      const [poList, supList] = await Promise.all([
        api.get<PurchaseOrder[]>('/purchase-orders/'),
        api.get<Supplier[]>('/suppliers/'),
      ])
      setPos(poList)
      setSuppliers(supList)
      if (supList.length && !supplierId) setSupplierId(supList[0].id)
    } catch (e: any) {
      setError(e.message)
    }
  }

  async function handleCreate(e: FormEvent) {
    e.preventDefault()
    setError('')
    const q = parseFloat(qty)
    const p = parseFloat(price)
    try {
      await api.post('/purchase-orders/', {
        supplier_id: supplierId,
        po_number: poNumber,
        ordered_at: new Date().toISOString().split('T')[0],
        currency: 'MYR',
        total_amount: q * p,
        status: 'draft',
        lines: [
          {
            line_no: 1,
            description,
            qty_ordered: q,
            uom,
            unit_price: p,
            amount: q * p,
          },
        ],
      })
      setPoNumber('')
      await loadData()
    } catch (e: any) {
      setError(e.message)
    }
  }

  async function issuePO(id: string) {
    try {
      await api.post(`/purchase-orders/${id}/issue`, {})
      await loadData()
    } catch (e: any) {
      setError(e.message)
    }
  }

  return (
    <div className="space-y-6">
      {error && (
        <div className="p-3 bg-red-50 text-red-700 rounded text-sm">{error}</div>
      )}

      <div className="bg-white rounded-lg border border-slate-200 p-5">
        <h2 className="text-sm font-semibold text-slate-800 mb-4">
          Create Purchase Order
        </h2>
        <form onSubmit={handleCreate} className="space-y-3">
          <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
            <input
              placeholder="PO Number (e.g. PO-2026-0001) *"
              value={poNumber}
              onChange={(e) => setPoNumber(e.target.value)}
              required
              className="border border-slate-300 rounded px-3 py-2 text-sm"
            />
            <select
              value={supplierId}
              onChange={(e) => setSupplierId(e.target.value)}
              required
              className="border border-slate-300 rounded px-3 py-2 text-sm"
            >
              <option value="">Select Supplier *</option>
              {suppliers.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.display_name}
                </option>
              ))}
            </select>
            <input
              placeholder="Description"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              required
              className="border border-slate-300 rounded px-3 py-2 text-sm"
            />
          </div>
          <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
            <input
              type="number"
              placeholder="Quantity"
              value={qty}
              onChange={(e) => setQty(e.target.value)}
              required
              className="border border-slate-300 rounded px-3 py-2 text-sm"
            />
            <select
              value={uom}
              onChange={(e) => setUom(e.target.value)}
              className="border border-slate-300 rounded px-3 py-2 text-sm"
            >
              <option value="pieces">pieces</option>
              <option value="kg">kg</option>
              <option value="tonnes">tonnes</option>
              <option value="metres">metres</option>
              <option value="litres">litres</option>
              <option value="boxes">boxes</option>
            </select>
            <input
              type="number"
              step="0.01"
              placeholder="Unit Price (RM)"
              value={price}
              onChange={(e) => setPrice(e.target.value)}
              required
              className="border border-slate-300 rounded px-3 py-2 text-sm"
            />
            <button
              type="submit"
              className="bg-blue-600 text-white rounded px-4 py-2 text-sm hover:bg-blue-700"
            >
              Create PO (Draft)
            </button>
          </div>
        </form>
      </div>

      <div className="bg-white rounded-lg border border-slate-200 overflow-hidden">
        <table className="w-full text-sm">
          <thead className="bg-slate-50 text-slate-600">
            <tr>
              <th className="text-left px-4 py-3 font-medium">PO Number</th>
              <th className="text-left px-4 py-3 font-medium">Supplier</th>
              <th className="text-left px-4 py-3 font-medium">Amount</th>
              <th className="text-left px-4 py-3 font-medium">Status</th>
              <th className="text-left px-4 py-3 font-medium">Actions</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-200">
            {pos.length === 0 ? (
              <tr>
                <td colSpan={5} className="px-4 py-6 text-center text-slate-500">
                  No purchase orders yet.
                </td>
              </tr>
            ) : (
              pos.map((po) => (
                <tr key={po.id} className="hover:bg-slate-50">
                  <td className="px-4 py-3 font-medium text-slate-800">
                    {po.po_number}
                  </td>
                  <td className="px-4 py-3 text-slate-600">
                    {suppliers.find((s) => s.id === po.supplier_id)?.display_name ||
                      po.supplier_id.slice(0, 8)}
                  </td>
                  <td className="px-4 py-3 text-slate-600">
                    RM {po.total_amount.toLocaleString()}
                  </td>
                  <td className="px-4 py-3">
                    <span className="inline-block px-2 py-0.5 rounded text-xs bg-slate-100 text-slate-700">
                      {po.status}
                    </span>
                  </td>
                  <td className="px-4 py-3">
                    {po.status === 'draft' && (
                      <button
                        onClick={() => issuePO(po.id)}
                        className="text-xs bg-blue-600 text-white px-3 py-1 rounded hover:bg-blue-700"
                      >
                        Issue PO
                      </button>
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
