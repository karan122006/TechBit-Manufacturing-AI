import { useEffect, useState } from 'react'
import { toast } from 'sonner'
import { api } from '../api'
import { GoodsReceipt, PurchaseOrder, fmtMoney } from '../types'
import { Alert } from '@/components/ui/alert'
import Icon from '../Icon'
import SelectField from '../components/SelectField'
import { above0, Field, from0, need, TextField, useForm } from '@/lib/form'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'

export default function GoodsReceipts() {
  const [grns, setGrns] = useState<GoodsReceipt[]>([])
  const [pos, setPos] = useState<PurchaseOrder[]>([])
  const [error, setError] = useState('')
  const form = useForm({ poId: '', grnNumber: '', warehouse: '', received: '', accepted: '', rejected: '0' }, (v) => ({
    poId: !v.poId && 'Choose a purchase order',
    grnNumber: need(v.grnNumber, 'a GRN number') || (grns.some((g) => g.grn_number.toLowerCase() === v.grnNumber.trim().toLowerCase()) && 'This GRN number is already used'),
    received: above0(v.received, 'the quantity received'),
    accepted: from0(v.accepted, 'the quantity accepted') || (Number(v.accepted) + Number(v.rejected) > Number(v.received) && 'Accepted and rejected add up to more than was received'),
    rejected: from0(v.rejected, 'the quantity rejected'),
  }))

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
    } catch (e: any) {
      setError(e.message)
    }
  }

  async function create() {
    const { poId, grnNumber, warehouse, received, accepted, rejected } = form.values
    try {
      // Get PO details to find po_line_id
      const po = await api.get<PurchaseOrder>(`/purchase-orders/${poId}`)
      const poLine = po.lines?.[0]
      if (!poLine) {
        toast.error('Selected PO has no line items.')
        return
      }

      const rec = parseFloat(received)
      const acc = parseFloat(accepted)
      const rej = parseFloat(rejected)
      const pending = Math.max(rec - acc - rej, 0)

      // Create GRN
      const grn = await api.post<GoodsReceipt>('/goods-receipts/', {
        po_id: poId,
        grn_number: grnNumber.trim(),
        received_at: new Date().toISOString(),
        warehouse_reference: warehouse.trim() || undefined,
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

      if (rej > 0) toast.warning(`Goods receipt ${grnNumber.trim()} recorded`, { description: `${rej} rejected. You will not be asked to pay for them.` })
      else toast.success(`Goods receipt ${grnNumber.trim()} recorded`)
      form.reset()
      await loadData()
    } catch (e: any) {
      toast.error('That did not work', { description: e.message })
    }
  }

  return (
    <div className="space-y-6">
      {error && (
        <Alert variant="destructive">{error}</Alert>
      )}

      <Card data-tour="goods-receipts" className="p-5">
        <h2 className="text-[15px] font-semibold text-slate-900 mb-4">
          Record a goods receipt and inspection
        </h2>
        <form noValidate onSubmit={form.submit(create)} className="grid grid-cols-1 items-start gap-4 sm:grid-cols-2 lg:grid-cols-6">
          <Field form={form} name="poId" label="Purchase order" className="lg:col-span-2">
            <SelectField value={form.values.poId} onValueChange={(poId) => form.set({ poId })} placeholder="Choose a purchase order"
              options={pos.filter((p) => p.status !== 'cancelled').map((p) => ({ value: p.id, label: `${p.po_number}, ${fmtMoney(p.total_amount)}` }))} />
          </Field>
          <TextField form={form} name="grnNumber" label="GRN number" placeholder="GRN-2026-0001" maxLength={100} className="lg:col-span-2" />
          <TextField form={form} name="warehouse" label="Warehouse (optional)" placeholder="WH-A" className="lg:col-span-2" />
          <TextField form={form} name="received" label="Received" type="number" min="0" step="any" />
          <TextField form={form} name="accepted" label="Passed inspection" type="number" min="0" step="any" className="lg:col-span-2" />
          <TextField form={form} name="rejected" label="Rejected" type="number" min="0" step="any" />
          <Button type="submit" className="self-end lg:col-span-2"><Icon name="plus" />Record receipt</Button>
        </form>
      </Card>

      <Card className="overflow-hidden">
        <Table>
          <TableHeader className="bg-slate-50 text-slate-600">
            <TableRow>
              <TableHead className="px-4 py-3">GRN Number</TableHead>
              <TableHead className="px-4 py-3">PO</TableHead>
              <TableHead className="px-4 py-3">Warehouse</TableHead>
              <TableHead className="px-4 py-3">Received Date</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {grns.length === 0 ? (
              <TableRow>
                <TableCell colSpan={4} className="px-4 py-6 text-center text-slate-500">
                  No goods receipts yet.
                </TableCell>
              </TableRow>
            ) : (
              grns.map((g) => (
                <TableRow key={g.id}>
                  <TableCell className="px-4 py-3 font-medium text-slate-800">
                    {g.grn_number}
                  </TableCell>
                  <TableCell className="px-4 py-3 text-slate-600">
                    {pos.find((p) => p.id === g.po_id)?.po_number || g.po_id.slice(0, 8)}
                  </TableCell>
                  <TableCell className="px-4 py-3 text-slate-600">
                    {g.warehouse_reference || '-'}
                  </TableCell>
                  <TableCell className="px-4 py-3 text-slate-600">
                    {new Date(g.received_at).toLocaleDateString()}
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
