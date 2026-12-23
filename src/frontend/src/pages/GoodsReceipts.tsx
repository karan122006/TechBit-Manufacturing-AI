import { FormEvent, useEffect, useState } from 'react'
import { api } from '../api'
import { GoodsReceipt, PurchaseOrder } from '../types'

export default function GoodsReceipts() {
  const [grns, setGrns] = useState<GoodsReceipt[]>([])
  const [pos, setPos] = useState<PurchaseOrder[]>([])
  const [poId, setPoId] = useState('')
  const [grnNumber, setGrnNumber] = useState('')
  const [warehouse, setWarehouse] = useState('WH-A')
  const [received, setReceived] = useState('700')
  const [accepted, setAccepted] = useState('600')
  const [rejected, setRejected] = useState('100')
  const [error, setError] = useState('')

  useEffect(() => {
    loadData()
  }, [])

  async function loadData() {
    try {
      const [grnList, poList] = await Promise.all([
        api.get<GoodsReceipt[]>('/goods-receipts/'),
        api.get<PurchaseOrder[]>('/purchase-orders/'),
      ])
      setGrns(grnList)
      setPos(poList)
      if (poList.length && !poId) setPoId(poList[0].id)
    } catch (e: any) {
      setError(e.message)
    }
  }

  async function handleCreate(e: FormEvent) {
    e.preventDefault()
    setError('')
    try {
      // Get PO details to find po_line_id
      const po = await api.get<PurchaseOrder>(`/purchase-orders/${poId}`)
      const poLine = po.lines?.[0]
      if (!poLine) {
        setError('Selected PO has no line items.')
        return
      }

      const rec = parseFloat(received)
      const acc = parseFloat(accepted)
      const rej = parseFloat(rejected)
      const pending = Math.max(rec - acc - rej, 0)

      // Create GRN
      const grn = await api.post<GoodsReceipt>('/goods-receipts/', {
        po_id: poId,
        grn_number: grnNumber,
        received_at: new Date().toISOString(),
        warehouse_reference: warehouse,
        lines: [
          {
            po_line_id: poLine.id,
            qty_received: rec,
            uom: poLine.uom,
          },
        ],
      })

      // Record quality inspection
      const grnLine = grn.lines?.[0]
      if (grnLine) {
        await api.post(`/goods-receipts/${grn.id}/quality-inspections`, {
          grn_line_id: grnLine.id,
          qty_inspected: rec,
          qty_accepted: acc,
          qty_rejected: rej,
          qty_pending: pending,
          inspection_date: new Date().toISOString().split('T')[0],
        })
      }

      setGrnNumber('')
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
          Record Goods Receipt & Quality Inspection
        </h2>
        <form onSubmit={handleCreate} className="space-y-3">
          <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
            <select
              value={poId}
              onChange={(e) => setPoId(e.target.value)}
              required
              className="border border-slate-300 rounded px-3 py-2 text-sm"
            >
              <option value="">Select PO *</option>
              {pos
                .filter((p) => p.status !== 'cancelled')
                .map((po) => (
                  <option key={po.id} value={po.id}>
                    {po.po_number} — RM {po.total_amount}
                  </option>
                ))}
            </select>
            <input
              placeholder="GRN Number *"
              value={grnNumber}
              onChange={(e) => setGrnNumber(e.target.value)}
              required
              className="border border-slate-300 rounded px-3 py-2 text-sm"
            />
            <input
              placeholder="Warehouse Reference"
              value={warehouse}
              onChange={(e) => setWarehouse(e.target.value)}
              className="border border-slate-300 rounded px-3 py-2 text-sm"
            />
          </div>
          <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
            <div>
              <label className="block text-xs text-slate-500 mb-1">
                Received Qty
              </label>
              <input
                type="number"
                value={received}
                onChange={(e) => {
                  const r = parseFloat(e.target.value) || 0
                  setReceived(e.target.value)
                  setAccepted(String(Math.max(r - 100, 0)))
                }}
                required
                className="w-full border border-slate-300 rounded px-3 py-2 text-sm"
              />
            </div>
            <div>
              <label className="block text-xs text-slate-500 mb-1">
                Accepted Qty
              </label>
              <input
                type="number"
                value={accepted}
                onChange={(e) => setAccepted(e.target.value)}
                required
                className="w-full border border-slate-300 rounded px-3 py-2 text-sm"
              />
            </div>
            <div>
              <label className="block text-xs text-slate-500 mb-1">
                Rejected Qty
              </label>
              <input
                type="number"
                value={rejected}
                onChange={(e) => setRejected(e.target.value)}
                required
                className="w-full border border-slate-300 rounded px-3 py-2 text-sm"
              />
            </div>
            <div className="flex items-end">
              <button
                type="submit"
                className="w-full bg-blue-600 text-white rounded px-4 py-2 text-sm hover:bg-blue-700"
              >
                Record GRN & Inspection
              </button>
            </div>
          </div>
        </form>
      </div>

      <div className="bg-white rounded-lg border border-slate-200 overflow-hidden">
        <table className="w-full text-sm">
          <thead className="bg-slate-50 text-slate-600">
            <tr>
              <th className="text-left px-4 py-3 font-medium">GRN Number</th>
              <th className="text-left px-4 py-3 font-medium">PO</th>
              <th className="text-left px-4 py-3 font-medium">Warehouse</th>
              <th className="text-left px-4 py-3 font-medium">Received Date</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-200">
            {grns.length === 0 ? (
              <tr>
                <td colSpan={4} className="px-4 py-6 text-center text-slate-500">
                  No goods receipts yet.
                </td>
              </tr>
            ) : (
              grns.map((g) => (
                <tr key={g.id} className="hover:bg-slate-50">
                  <td className="px-4 py-3 font-medium text-slate-800">
                    {g.grn_number}
                  </td>
                  <td className="px-4 py-3 text-slate-600">
                    {pos.find((p) => p.id === g.po_id)?.po_number || g.po_id.slice(0, 8)}
                  </td>
                  <td className="px-4 py-3 text-slate-600">
                    {g.warehouse_reference || '-'}
                  </td>
                  <td className="px-4 py-3 text-slate-600">
                    {new Date(g.received_at).toLocaleDateString()}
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
