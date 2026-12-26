import { Badge, BadgeProps } from '@/components/ui/badge'

// One colour per meaning: green done, blue moving along, amber needs a look, red blocked.
const TONE: Record<string, BadgeProps['variant']> = {
  paid: 'success', approved: 'success', resolved: 'success', fulfilled: 'success', active: 'success',
  awaiting_approval: 'info', partially_paid: 'info', issued: 'info',
  extraction_review: 'warning', partially_fulfilled: 'warning', escalated: 'warning', received: 'warning', invited: 'warning',
  exception: 'danger', rejected: 'danger', open: 'danger',
}

export default function StatusBadge({ status }: { status: string }) {
  return <Badge variant={TONE[status] || 'neutral'} className="whitespace-nowrap">{status.replace(/_/g, ' ')}</Badge>
}
