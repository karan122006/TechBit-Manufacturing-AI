import { useState } from 'react'
import { toast } from 'sonner'
import { api } from '../api'
import { rowState, useApi } from '../useApi'
import { Supplier } from '../types'
import StatusBadge from '../components/StatusBadge'
import Icon from '../Icon'
import { email, need, TextField, useForm } from '@/lib/form'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'

export default function Suppliers() {
  const list = useApi<Supplier[]>('/suppliers/', [])
  const suppliers = list.data
  const [loading, setLoading] = useState(false)

  const form = useForm({ name: '', taxId: '', email: '' }, (v) => ({
    name: need(v.name, 'the supplier name') || (suppliers.some((s) => s.display_name.toLowerCase() === v.name.trim().toLowerCase()) && 'This supplier is already on your list'),
    taxId: !!v.taxId.trim() && !/^[A-Za-z0-9-]{5,20}$/.test(v.taxId.trim()) && 'Use 5 to 20 letters and numbers, like C25845632020',
    email: email(v.email),
  }))

  async function create() {
    setLoading(true)
    const { name, taxId, email } = form.values
    try {
      await api.post('/suppliers/', {
        display_name: name.trim(), tax_id: taxId.trim() || undefined, sst_number: taxId.trim() || undefined, contact_email: email.trim() || undefined,
      })
      toast.success(`${name.trim()} added`)
      form.reset()
      await list.reload()
    } catch (e: any) {
      toast.error('That did not work', { description: e.message })
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="space-y-6">
      <Card data-tour="suppliers" className="p-5">
        <h2 className="text-[15px] font-semibold text-slate-900 mb-4">
          Add a supplier
        </h2>
        <form noValidate onSubmit={form.submit(create)} className="grid grid-cols-1 items-start gap-4 md:grid-cols-[1.4fr_1fr_1.4fr_auto]">
          <TextField form={form} name="name" label="Supplier name" maxLength={255} />
          <TextField form={form} name="taxId" label="Tax ID (optional)" />
          <TextField form={form} name="email" label="Contact email (optional)" type="email" hint="Used when you escalate a problem to them" />
          <Button type="submit" disabled={loading} className="md:mt-7"><Icon name="plus" />{loading ? 'Adding…' : 'Add supplier'}</Button>
        </form>
      </Card>

      <Card className="overflow-hidden">
        <Table>
          <TableHeader className="bg-slate-50 text-slate-600">
            <TableRow>
              <TableHead className="px-4 py-3">Name</TableHead>
              <TableHead className="px-4 py-3">Tax ID</TableHead>
              <TableHead className="px-4 py-3">Email</TableHead>
              <TableHead className="px-4 py-3">Status</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {rowState(list.loading, list.error, suppliers.length === 0, 'No suppliers yet. Add one above, or import them on the Integrations page.') ? (
              <TableRow>
                <TableCell colSpan={4} role="status" className="px-4 py-6 text-center text-slate-500">
                  {rowState(list.loading, list.error, suppliers.length === 0, 'No suppliers yet. Add one above, or import them on the Integrations page.')}
                </TableCell>
              </TableRow>
            ) : (
              suppliers.map((s) => (
                <TableRow key={s.id}>
                  <TableCell className="px-4 py-3 font-medium text-slate-800">
                    {s.display_name}
                  </TableCell>
                  <TableCell className="px-4 py-3 text-slate-600">{s.tax_id || '-'}</TableCell>
                  <TableCell className="px-4 py-3 text-slate-600">
                    {s.contact_email || '-'}
                  </TableCell>
                  <TableCell className="px-4 py-3">
                    <StatusBadge status="active" />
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
