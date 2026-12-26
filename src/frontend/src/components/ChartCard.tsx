import { ReactNode, useState } from 'react'
import Icon from '../Icon'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'

interface ChartCardProps {
  title: string; description: string; head: string[]; rows: (string | number)[][]
  empty?: string; actions?: ReactNode; className?: string; children: ReactNode
}

// A chart with its exact numbers one click away.
export default function ChartCard({ title, description, head, rows, empty, actions, className, children }: ChartCardProps) {
  const [table, setTable] = useState(false)
  return (
    <Card className={className}>
      <CardHeader className="flex-row flex-wrap items-start justify-between gap-3 space-y-0 p-5 pb-3">
        <div className="space-y-1.5"><CardTitle className="text-base">{title}</CardTitle><CardDescription>{description}</CardDescription></div>
        <div className="flex items-center gap-2">
          {actions}
          <Button variant="ghost" size="icon" className="h-8 w-8 text-muted-foreground" aria-pressed={table}
            aria-label={`Show ${title} as a ${table ? 'chart' : 'table'}`} title={table ? 'Show chart' : 'Show table'} onClick={() => setTable(!table)}>
            <Icon name={table ? 'chart' : 'table'} />
          </Button>
        </div>
      </CardHeader>
      <CardContent className="p-5 pt-0">
        {empty ? <p className="py-10 text-center text-sm text-muted-foreground">{empty}</p> : !table ? children : (
          <Table>
            <TableHeader><TableRow>{head.map((h, i) => <TableHead key={h} className={i ? 'text-right' : ''}>{h}</TableHead>)}</TableRow></TableHeader>
            <TableBody>{rows.map((r) => <TableRow key={r[0]}>{r.map((c, i) => <TableCell key={i} className={i ? 'text-right' : 'font-medium'}>{c}</TableCell>)}</TableRow>)}</TableBody>
          </Table>
        )}
      </CardContent>
    </Card>
  )
}
