import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from './api'

// One way for every page to load data: a loading flag (so an empty list is never shown while
// data is still on its way), the error message, and reload() after a change.
export function useApi<T>(path: string | null, initial: T) {
  const [data, setData] = useState<T>(initial)
  const [loading, setLoading] = useState<boolean>(!!path)
  const [error, setError] = useState('')
  const seq = useRef(0)

  const reload = useCallback(async () => {
    if (!path) return
    const mine = ++seq.current
    setLoading(true)
    setError('')
    try {
      const d = await api.get<T>(path)
      if (mine === seq.current) setData(d)
    } catch (e: any) {
      if (mine === seq.current) setError(e.message || 'Could not load')
    } finally {
      if (mine === seq.current) setLoading(false)
    }
  }, [path])

  useEffect(() => { reload() }, [reload])
  return { data, setData, loading, error, reload }
}

// A table row that says what is happening instead of "nothing here" while loading or after an error.
export function rowState(loading: boolean, error: string, empty: boolean, emptyText: string): string | null {
  if (loading) return 'Loading…'
  if (error) return `Could not load: ${error}`
  return empty ? emptyText : null
}
