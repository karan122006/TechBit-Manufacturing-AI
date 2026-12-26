export type Money = string | number

export function fmtMoney(v: Money | undefined | null): string {
  const n = Number(v || 0)
  return `RM ${n.toLocaleString('en-MY', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
}

export interface User {
  id: string
  email: string
  full_name: string
  role: string
  position?: string | null
  invited: boolean
  is_active: boolean
  created_at: string
}

export function initials(name: string): string {
  return name.split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0].toUpperCase()).join('')
}

export interface Organization {
  id: string
  name: string
  slug: string
  currency: string
  tax_id: string | null
  positions: string[] | null
}

export interface Supplier {
  id: string
  org_id: string
  display_name: string
  tax_id?: string
  contact_email?: string
  bank_last4?: string
  w9_on_file: boolean
}

export interface PurchaseOrderLine {
  id: string
  po_id: string
  line_no: number
  description: string
  sku?: string
  supplier_item_code?: string
  qty_ordered: Money
  uom: string
  unit_price: Money
  amount: Money
  qty_received_cumulative: Money
  qty_invoiced_cumulative: Money
  qty_accepted_cumulative: Money
  qty_rejected_cumulative: Money
}

export interface PurchaseOrder {
  id: string
  org_id: string
  supplier_id: string
  po_number: string
  status: string
  ordered_at: string
  delivery_date?: string
  total_amount: Money
  currency: string
  lines?: PurchaseOrderLine[]
}

export interface GoodsReceiptLine {
  id: string
  grn_id: string
  po_line_id: string
  qty_received: number
  uom: string
}

export interface GoodsReceipt {
  id: string
  org_id: string
  po_id: string
  grn_number: string
  received_at: string
  warehouse_reference?: string
  lines?: GoodsReceiptLine[]
}

export interface FieldEvidence {
  page?: number
  norm_bbox?: number[] | null
  bbox?: number[] | null
  text?: string
  ocr_score?: number | null
  source?: string
}

export interface InvoiceField {
  id: string
  field: string
  value: string
  confidence: number
  source: string
  version: number
  validation_status: string
  bbox?: string | null
}

export interface InvoiceLine {
  id: string
  line_no: number
  description: string
  sku?: string
  qty?: number
  uom?: string
  unit_price?: Money
  amount?: Money
  po_line_id?: string | null
  hs_code?: string | null
  discount_pct?: string | null
  tax_rate?: string | null
  batch?: string | null
}

export interface InvoiceEntity {
  id: string
  label?: string | null
  value: string
  normalized_value?: string | null
  entity_type: string
  type?: string
  page?: number
  bbox?: string | null
  confidence?: number | null
  source_engine?: string
}

export interface Invoice {
  id: string
  org_id: string
  document_id?: string
  supplier_id?: string
  po_id?: string
  invoice_number: string
  invoice_date?: string
  due_date?: string
  tax_rate?: string | null
  tax_country?: string | null
  jurisdiction_confidence?: string | null
  entities?: InvoiceEntity[]
  extra_fields?: InvoiceEntity[]
  total?: Money
  subtotal?: Money
  tax: Money
  currency: string
  status: string
  doc_confidence?: number
  gate_passed: boolean
  remaining_amount?: Money
  paid_amount?: Money
  lines?: InvoiceLine[]
  fields?: InvoiceField[]
  payment_terms?: string
  exceptions?: ExceptionItem[]
}

export interface ExceptionItem {
  id: string
  org_id: string
  invoice_id: string
  type: string
  status: string
  assigned_role?: string
  escalated_to_id?: string | null
  escalated_to_name?: string | null
  priority?: string | null
  serious: boolean
  amount_at_risk: Money
  reason: string
  recommended_resolution?: string
  created_at?: string
}

export interface DashboardKPIs {
  total_ap: Money
  approved_total: Money
  overdue_amount?: Money
  due_in_7_days?: Money
  due_in_30_days?: Money
  due_in_7_count?: number
  due_in_30_count?: number
  amount_at_risk?: Money
  awaiting_approval_count: number
  open_exceptions: number
  overdue_invoices: number
  upcoming_obligations: Money
  po_commitments: Money
  total_invoices: number
  auto_processing_rate: number
}

export interface Payment {
  id: string
  invoice_id: string
  amount: Money
  currency: string
  payment_date: string
  status: string
  method?: string
  reference?: string
}
