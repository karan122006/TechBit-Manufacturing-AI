const API_BASE = '/api/v1'

function getToken(): string | null {
  return localStorage.getItem('techbit_token')
}

export function setToken(token: string | null) {
  if (token) {
    localStorage.setItem('techbit_token', token)
  } else {
    localStorage.removeItem('techbit_token')
  }
}

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const token = getToken()
  const headers: Record<string, string> = {
    ...(options.headers as Record<string, string> || {}),
  }

  if (token) {
    headers['Authorization'] = `Bearer ${token}`
  }

  // Don't set Content-Type for FormData (browser sets boundary)
  if (!(options.body instanceof FormData) && options.body && !headers['Content-Type']) {
    headers['Content-Type'] = 'application/json'
  }

  const res = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers,
  })

  if (res.status === 401 && token) {
    // A signed-in session ended (expired, signed out elsewhere, or the password changed).
    setToken(null)
    window.location.reload()
    throw new Error('Session expired. Please sign in again.')
  }

  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }))
    const d = err.detail
    const text = typeof d === 'string' ? d
      : Array.isArray(d) ? d.map((x: any) => x.msg || String(x)).join('; ')
      : d && typeof d === 'object' ? (d.message || d.code || JSON.stringify(d))
      : ''
    throw new Error(text || `Request failed (${res.status})`)
  }

  // Any change may alter the to-do counts in the menu (see Layout)
  if (options.method !== 'GET') window.dispatchEvent(new Event('eunomic:changed'))

  if (res.status === 204) {
    return {} as T
  }

  return res.json()
}

export const api = {
  post: <T = any>(path: string, body?: any) =>
    request<T>(path, { method: 'POST', body: body ? JSON.stringify(body) : undefined }),
  postForm: <T = any>(path: string, form: FormData) =>
    request<T>(path, { method: 'POST', body: form }),
  get: <T = any>(path: string) => request<T>(path, { method: 'GET' }),
  put: <T = any>(path: string, body?: any) =>
    request<T>(path, { method: 'PUT', body: body ? JSON.stringify(body) : undefined }),
  del: <T = any>(path: string) =>
    request<T>(path, { method: 'DELETE' }),
}
