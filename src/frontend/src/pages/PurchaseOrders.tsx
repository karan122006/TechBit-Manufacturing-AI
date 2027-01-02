import { useEffect, useState } from 'react'
import { toast } from 'sonner'
import { api } from '../api'
import { PurchaseOrder, Supplier, fmtMoney } from '../types'
import StatusBadge from '../components/StatusBadge'
import { Alert } from '@/components/ui/alert'
import Icon from '../Icon'
import SelectField from '../components/SelectField'
import { above0, Field, need, TextField, useForm } from '@/lib/form'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'

export default function PurchaseOrders() {
  const [pos, setPos] = useState<PurchaseOrder[]>([])
  const [suppliers, setSuppliers] = useState<Supplier[]>([])
  const [error, setError] = useState('')
  const form = useForm({ poNumber: '', supplierId: '', description: '', qty: '', uom: 'pieces', price: '' }, (v) => ({
    poNumber: need(v.poNumber, 'a PO number') || (pos.some((p) => p.po_number.toLowerCase() === v.poNumber.trim().toLowerCase()) && 'This PO number is already used'),
    supplierId: !v.supplierId && 'Choose a supplier',
    description: need(v.description, 'what you are ordering'),
    qty: above0(v.qty, 'a quantity'),
    price: above0(v.price, 'a unit price'),
  }))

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
    } catch (e: any) {
      setError(e.message)
    }
  }

  async function create() {
    const { poNumber, supplierId, description, uom } = form.values
    const q = Number(form.values.qty)
    const p = Number(form.values.price)
    const amount = Math.round(q * p * 100) / 100
    try {
      await api.post('/purchase-orders/', {
        supplier_id: supplierId,
        po_number: poNumber.trim(),
        ordered_at: new Date().toISOString().split('T')[0],
        currency: 'MYR',
        total_amount: amount,
        status: 'draft',
        lines: [{ line_no: 1, description: description.trim(), qty_ordered: q, uom, unit_price: p, amount }],
      })
      toast.warning(`Purchase order ${poNumber.trim()} saved as a draft`, { description: 'Issue it when you are ready to send it.' })
      form.reset()
      await loadData()
    } catch (e: any) {
      toast.error('That did not work', { description: e.message })
    }
  }

  async function issuePO(id: string) {
    try {
      await api.post(`/purchase-orders/${id}/issue`, {})
      toast.success('Purchase order issued')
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

      <Card data-tour="purchase-orders" className="p-5">
        <h2 className="text-[15px] font-semibold text-slate-900 mb-4">
          New purchase order
        </h2>
        <form noValidate onSubmit={form.submit(create)} className="grid grid-cols-1 items-start gap-4 sm:grid-cols-2 lg:grid-cols-6">
          <TextField form={form} name="poNumber" label="PO number" placeholder="PO-2026-0001" maxLength={100} className="lg:col-span-2" />
          <Field form={form} name="supplierId" label="Supplier" className="lg:col-span-2">
            <SelectField value={form.values.supplierId} onValueChange={(supplierId) => form.set({ supplierId })} placeholder="Choose a supplier"
              options={suppliers.map((s) => ({ value: s.id, label: s.display_name }))} />
          </Field>
          <TextField form={form} name="description" label="Item" placeholder="Brake pad set" maxLength={500} className="lg:col-span-2" />
          <TextField form={form} name="qty" label="Quantity" type="number" min="0" step="any" />
          <Field form={form} name="uom" label="Unit">
            <SelectField value={form.values.uom} onValueChange={(uom) => form.set({ uom })} options={['pieces', 'kg', 'tonnes', 'metres', 'litres', 'boxes'].map((u) => ({ value: u, label: u }))} />
          </Field>
          <TextField form={form} name="price" label="Unit price (RM)" type="number" min="0" step="0.01" />
          <div className="self-end pb-1 text-sm text-muted-foreground lg:col-span-2">Total <b className="text-foreground tabular-nums">{fmtMoney((Number(form.values.qty) || 0) * (Number(form.values.price) || 0))}</b></div>
          <Button type="submit" className="self-end"><Icon name="plus" />Save draft</Button>
        </form>
      </Card>

      <Card className="overflow-hidden">
        <Table>
          <TableHeader className="bg-slate-50 text-slate-600">
            <TableRow>
              <TableHead className="px-4 py-3">PO number</TableHead>
              <TableHead className="px-4 py-3">Supplier</TableHead>
              <TableHead className="px-4 py-3">Amount</TableHead>
              <TableHead className="px-4 py-3">Status</TableHead>
              <TableHead className="px-4 py-3">Actions</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {pos.length === 0 ? (
              <TableRow>
                <TableCell colSpan={5} className="px-4 py-6 text-center text-slate-500">
                  No purchase orders yet.
                </TableCell>
              </TableRow>
            ) : (
              pos.map((po) => (
                <TableRow key={po.id}>
                  <TableCell className="px-4 py-3 font-medium text-slate-800">
                    {po.po_number}
                  </TableCell>
                  <TableCell className="px-4 py-3 text-slate-600">
                    {suppliers.find((s) => s.id === po.supplier_id)?.display_name ||
                      po.supplier_id.slice(0, 8)}
                  </TableCell>
                  <TableCell className="px-4 py-3 text-slate-600">
                    {fmtMoney(po.total_amount)}
                  </TableCell>
                  <TableCell className="px-4 py-3">
                    <StatusBadge status={po.status} />
                  </TableCell>
                  <TableCell className="px-4 py-3">
                    {po.status === 'draft' && (
                      <Button size="sm"
                        onClick={() => issuePO(po.id)}
                      >
                        Issue PO
                      </Button>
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
