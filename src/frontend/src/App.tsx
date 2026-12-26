import { useEffect, useState } from 'react'
import Layout, { PageKey } from './Layout'
import { api, setToken } from './api'
import { Organization, User } from './types'
import Login from './pages/Login'
import Dashboard from './pages/Dashboard'
import Suppliers from './pages/Suppliers'
import PurchaseOrders from './pages/PurchaseOrders'
import GoodsReceipts from './pages/GoodsReceipts'
import Invoices from './pages/Invoices'
import Review from './pages/Review'
import Matching from './pages/Matching'
import Exceptions from './pages/Exceptions'
import Payments from './pages/Payments'
import Integrations from './pages/Integrations'
import Team from './pages/Team'
import AccountLink, { linkFromLocation } from './pages/AccountLink'

export default function App() {
  const [user, setUser] = useState<User | null>(null)
  const [, setOrgs] = useState<Organization[]>([])
  const [currentPage, setCurrentPage] = useState<PageKey>('dashboard')
  const [pageFilter, setPageFilter] = useState<string | undefined>(undefined)
  const [reviewInvoiceId, setReviewInvoiceId] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [accountLink, setAccountLink] = useState(linkFromLocation)

  useEffect(() => {
    const token = localStorage.getItem('techbit_token')
    if (!token) {
      setLoading(false)
      return
    }
    loadUser()
  }, [])

  async function loadUser() {
    try {
      const me = await api.get<User>('/auth/me')
      setUser(me)
      const userOrgs = await api.get<Organization[]>('/orgs/')
      setOrgs(userOrgs)
    } catch (e) {
      setToken(null)
      setUser(null)
    } finally {
      setLoading(false)
    }
  }

  async function handleLogin(email: string, password: string) {
    const res = await api.post<{ access_token: string }>('/auth/login', { email, password })
    setToken(res.access_token)
    await loadUser()
  }

  async function handleSignup(f: { full_name: string; email: string; password: string; company: string }) {
    if (!f.company.trim()) throw new Error('Company name is required')
    await api.post('/auth/register', { email: f.email, full_name: f.full_name || f.email, password: f.password })
    const res = await api.post<{ access_token: string }>('/auth/login', { email: f.email, password: f.password })
    setToken(res.access_token)
    const base = f.company.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 40) || 'company'
    await api.post('/orgs/', { name: f.company.trim(), slug: `${base}-${Math.random().toString(36).slice(2, 7)}` })
    // sign in again so the session carries the new company
    const again = await api.post<{ access_token: string }>('/auth/login', { email: f.email, password: f.password })
    setToken(again.access_token)
    await loadUser()
  }

  async function handleLogout() {
    try { await api.post('/auth/logout', {}) } catch { /* still clear local session */ }
    setToken(null)
    setUser(null)
    setOrgs([])
  }

  function navigate(page: PageKey, filter?: string) {
    setCurrentPage(page)
    setPageFilter(filter)
    window.scrollTo(0, 0)
  }

  if (loading) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-slate-50">
        <div className="text-slate-600">Loading TechBit...</div>
      </div>
    )
  }

  if (accountLink) {
    return <AccountLink kind={accountLink.kind} token={accountLink.token} onDone={() => setAccountLink(null)} />
  }

  if (!user) {
    return <Login onLogin={handleLogin} onSignup={handleSignup} />
  }

  return (
    <Layout
      currentPage={currentPage}
      onNavigate={(p) => navigate(p, undefined)}
      onLogout={handleLogout}
      user={user}
    >
      {currentPage === 'dashboard' && <Dashboard onNavigate={navigate} onOpenReview={(id) => { setReviewInvoiceId(id); navigate('review') }} />}
      {currentPage === 'suppliers' && <Suppliers />}
      {currentPage === 'purchase-orders' && <PurchaseOrders />}
      {currentPage === 'goods-receipts' && <GoodsReceipts />}
      {currentPage === 'invoices' && (
        <Invoices filter={pageFilter} onNavigate={navigate} onOpenReview={(id) => { setReviewInvoiceId(id); navigate('review') }} />
      )}
      {currentPage === 'review' && <Review initialInvoiceId={reviewInvoiceId} onNavigate={navigate} />}
      {currentPage === 'matching' && <Matching />}
      {currentPage === 'exceptions' && <Exceptions user={user} filter={pageFilter} onNavigate={navigate} />}
      {currentPage === 'payments' && <Payments />}
      {currentPage === 'integrations' && <Integrations />}
      {currentPage === 'team' && <Team me={user} />}
    </Layout>
  )
}
