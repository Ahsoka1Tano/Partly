import {
  ArrowLeft, ShoppingCart, Check, Bell, Bot, CalendarClock, ChevronRight, CircleAlert, CircleCheck, Trash2, X,
  Grid2X2, Heart, House, Layers, LogOut, Package, Plus, Search,
  ShoppingBag, SlidersHorizontal, UserRound, Wallet, CreditCard,
} from 'lucide-react'
import { useEffect, useMemo, useRef, useState, type FormEvent } from 'react'
import { api, ApiError, createIdempotentPost, day, mode, money, type Decision, type Order, type Overview, type Payment, type Product, type Selections, type User } from './api'
import { Admin } from './Admin'
import { Categories, categoryIcons, diverseProducts } from './Categories'
import { SortMenu } from './SortMenu'
import { Forecast, Spending } from './FinanceViews'
import { FinancialProfile } from './FinancialProfile'
import { addDays, AvatarMark, LimitChain, Logo, Modal, ProductImage, Ribbon, statusLabels, type Part } from './ui'

const emptySelections: Selections = { cart: [], favorite: [] }
const sections = [
  ['home', 'Маркетплейс', House], ['finance', 'Partly Финансы', Wallet], ['installments', 'Рассрочки', Layers],
  ['payments', 'Платежи', CreditCard],
] as const
const deliveryLabels: Record<Order['delivery_status'], string> = {
  placed: 'Оформлен', packing: 'Собираем', in_transit: 'В пути', ready: 'Можно забрать', received: 'Получен',
}
const currentPage = () => {
  const hash = window.location.hash.slice(1)
  if (!hash) window.history.replaceState(window.history.state, '', '#home')
  return hash === 'analytics' ? 'finance' : hash || 'home'
}
const go = (page: string) => { window.location.hash = page }
const todayIso = () => new Date().toISOString().slice(0, 10)
const plural = (n: number, one: string, few: string, many: string) => {
  const mod10 = n % 10, mod100 = n % 100
  return mod10 === 1 && mod100 !== 11 ? one : mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14) ? few : many
}
const splitAmounts = (total: number, count: number) => {
  const base = Math.floor(total / count), rest = total % count
  return Array.from({ length: count }, (_, index) => base + (index < rest ? 1 : 0))
}
const partCaption = (index: number) => index === 0 ? 'Сегодня' : undefined

function AccountForm({ onUser, demo }: { onUser: (user: User) => Promise<void>; demo: boolean }) {
  const [signup, setSignup] = useState(false)
  const [error, setError] = useState('')
  const [pending, setPending] = useState(false)
  async function submit(event?: FormEvent<HTMLFormElement>) {
    event?.preventDefault()
    setPending(true)
    setError('')
    try {
      const path = event ? signup ? 'register' : 'login' : 'demo'
      const data = event ? Object.fromEntries(new FormData(event.currentTarget)) : undefined
      await onUser(await api<User>('/auth/' + path, 'POST', data))
    } catch (problem) {
      setError(problem instanceof Error ? problem.message : 'Не удалось войти')
    } finally { setPending(false) }
  }
  return <>
    <div className="tabs" role="group" aria-label="Аккаунт">
      {['Вход', 'Регистрация'].map((title, i) => <button key={title} aria-pressed={signup === Boolean(i)} disabled={pending}
        onClick={() => { setSignup(Boolean(i)); setError('') }}>{title}</button>)}
    </div>
    {!signup && demo && <div className="demo-offer">
      <p>В демо уже настроен виртуальный финансовый профиль с балансом 25&nbsp;000&nbsp;₽.</p>
      <button className="button primary block" onClick={() => void submit()} disabled={pending}>Войти в демо-профиль</button>
    </div>}
    <form className="form" onSubmit={submit}>
      {signup && <label>Имя<input name="name" required maxLength={60} autoComplete="name" /></label>}
      <label>Электронная почта<input name="email" type="email" required autoComplete="username" /></label>
      <label>Пароль<input name="password" type="password" minLength={8} required autoComplete={signup ? 'new-password' : 'current-password'} /></label>
      <button className="button dark block" disabled={pending}>{signup ? 'Создать аккаунт' : 'Войти'}</button>
    </form>
    {error && <p className="error" role="alert">{error}</p>}
  </>
}

export function App() {
  const [financeTab, setFinanceTab] = useState('Обзор')
  const [completedOrders, setCompletedOrders] = useState(false)
  const [page, setPage] = useState(currentPage)
  const [user, setUser] = useState<User | null>(null)
  const [overview, setOverview] = useState<Overview | null>(null)
  const [products, setProducts] = useState<Product[]>([])
  const [categories, setCategories] = useState<string[]>([])
  const [categoriesOpen, setCategoriesOpen] = useState(false)
  const [selections, setSelections] = useState(emptySelections)
  const [search, setSearch] = useState('')
  const [category, setCategory] = useState('')
  const [sort, setSort] = useState('popular')
  const [demo, setDemo] = useState(false)
  const [telegramEnabled, setTelegramEnabled] = useState(false)
  const [personalSync, setPersonalSync] = useState(false)
  const [telegramLink, setTelegramLink] = useState('')
  const [modal, setModal] = useState<'limit' | 'account' | 'topup' | 'checkout' | 'clear' | null>(null)
  const [basket, setBasket] = useState<Product[]>([])
  const [decision, setDecision] = useState<Decision | null>(null)
  const [rating, setRating] = useState(0)
  const [pending, setPending] = useState(false)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [mutate] = useState(() => createIdempotentPost())
  const isPending = useRef(false)

  const refreshVersion = useRef(0)
  const favoriteRequests = useRef(new Set<number>())
  const selectionVersion = useRef({ cart: 0, favorite: 0 })
  async function refresh() {
    const version = ++refreshVersion.current
    const revision = { ...selectionVersion.current }
    const [data, selected] = await Promise.all([api<Overview>('/overview'), api<Selections>('/selections')])
    if (version !== refreshVersion.current) return
    setOverview(data)
    // A navigation refresh may finish after a more recent click.
    const keepCart = revision.cart !== selectionVersion.current.cart
    const keepFavorites = favoriteRequests.current.size > 0 || revision.favorite !== selectionVersion.current.favorite
    setSelections(previous => ({
      cart: keepCart ? previous.cart : selected.cart,
      favorite: keepFavorites ? previous.favorite : selected.favorite,
    }))
  }

  const [readThrough, setReadThrough] = useState(0)
  const unreadNotices = overview?.notices.filter(item => !item.read && item.id > readThrough) ?? []
  const newestUnread = unreadNotices[0]?.id
  useEffect(() => {
    if (page !== 'notices' || !newestUnread) return
    let active = true
    void api('/notices/read?through=' + newestUnread, 'POST')
      .then(() => { if (active) setReadThrough(previous => Math.max(previous, newestUnread)) })
      .catch(() => { if (active) setError('Не удалось отметить уведомления прочитанными. Откройте раздел ещё раз.') })
    return () => { active = false }
  }, [page, newestUnread])

  function showPage(nextPage: string) {
    setMessage('')
    setPage(nextPage)
    setFinanceTab('Обзор')
    setCompletedOrders(false)
    if (nextPage === 'home') { setCategory(''); setSearch('') }
    setCategoriesOpen(false)
    window.scrollTo(0, 0)
  }

  const signedIn = useRef(false)
  signedIn.current = user !== null
  useEffect(() => {
    if (!personalSync || !user?.telegram_linked || page !== 'finance') return
    const update = () => {
      if (document.visibilityState === 'visible' && !document.querySelector('dialog[open]'))
        void refresh().catch(() => undefined)
    }
    window.addEventListener('focus', update)
    const timer = window.setInterval(update, 20000)
    return () => { window.removeEventListener('focus', update); clearInterval(timer) }
  }, [page, user?.telegram_linked, personalSync])
  useEffect(() => {
    // Virtual time can move on the server (admin panel), so each navigation pulls fresh balances.
    const update = () => {
      showPage(currentPage())
      if (signedIn.current) void refresh().catch(() => undefined)
    }
    window.addEventListener('hashchange', update)
    return () => window.removeEventListener('hashchange', update)
  }, [])

  useEffect(() => {
    let active = true
    async function load() {
      try {
        const [catalog, config, account] = await Promise.all([
          api<{ categories: string[]; products: Product[] }>('/products'),
          api<{ demo_enabled: boolean; telegram_enabled: boolean; personal_sync: boolean }>('/status'),
          api<User>('/me').catch((problem: unknown) => {
            if (problem instanceof ApiError && problem.status === 401) return null
            throw problem
          }),
        ])
        if (!active) return
        setProducts(catalog.products)
        setCategories(catalog.categories)
        setDemo(config.demo_enabled)
        setTelegramEnabled(config.telegram_enabled)
        setPersonalSync(config.personal_sync)
        setUser(account)
        if (account) await refresh()
      } catch {
        if (active) setError('Не удалось загрузить Partly. Проверьте, что сервер запущен, и обновите страницу.')
      } finally { if (active) setLoading(false) }
    }
    void load()
    return () => { active = false }
  }, [])

  useEffect(() => {
    if (!message) return
    const timer = window.setTimeout(() => setMessage(''), 4000)
    return () => window.clearTimeout(timer)
  }, [message])

  async function run(work: () => Promise<void>) {
    if (isPending.current) return
    isPending.current = true
    setPending(true)
    setError('')
    setMessage('')
    try { await work() } catch (problem) {
      setError(problem instanceof Error ? problem.message : 'Не удалось выполнить операцию')
    } finally { isPending.current = false; setPending(false) }
  }

  function requireUser(action: () => void) {
    if (user) action()
    else setModal('account')
  }

  function toggleFavorite(id: number, button: HTMLButtonElement) {
    if (!user) return setModal('account')
    const requests = favoriteRequests.current
    if (requests.has(id)) return
    const selected = !selections.favorite.includes(id)
    const apply = (add: boolean) => setSelections(prev => ({
      ...prev, favorite: [...prev.favorite.filter(item => item !== id), ...(add ? [id] : [])],
    }))
    requests.add(id)
    setError('')
    apply(selected)
    if (!matchMedia('(prefers-reduced-motion: reduce)').matches) {
      button.querySelector('svg')?.animate(
        (selected ? [1, .78, 1.32, .94, 1] : [1, .76, 1]).map(scale => ({ transform: `scale(${scale})` })),
        { duration: selected ? 350 : 190, easing: 'ease-out' },
      )
    }
    void api(`/selections/favorite/${id}?selected=${selected}`, 'PUT').catch(() => {
      if (requests !== favoriteRequests.current) return
      apply(!selected)
      setError('Не удалось изменить избранное. Попробуйте ещё раз.')
    }).finally(() => {
      requests.delete(id)
      selectionVersion.current.favorite++
    })
  }

  function toggleCart(product: Product) {
    requireUser(() => void run(async () => {
      const selected = !selections.cart.includes(product.id)
      await api(`/selections/cart/${product.id}?selected=${selected}`, 'PUT')
      selectionVersion.current.cart++
      setSelections((previous) => ({
        ...previous, cart: [...previous.cart.filter(id => id !== product.id), ...(selected ? [product.id] : [])],
      }))
    }))
  }

  function checkout(items: Product[]) {
    requireUser(() => { setError(''); setBasket(items); setDecision(null); setRating(0); setModal('checkout') })
  }

  function quote() {
    return run(async () => setDecision(await api<Decision>('/quote', 'POST', { product_ids: basket.map((p) => p.id) })))
  }

  function rate(score: number) {
    if (!decision?.id) return
    const id = decision.id
    setRating(score)
    void api(`/quotes/${id}/rating`, 'POST', { score }).catch(() => setRating(0))
  }

  function purchase(method: 'wallet' | 'bnpl') {
    return run(async () => {
      const result = await mutate<{ approved: boolean; decision?: Decision }>('/checkout', { product_ids: basket.map((p) => p.id), method })
      if (!result.approved && result.decision) { setDecision(result.decision); return }
      setModal(null)
      const nextPage = method === 'bnpl' ? 'installments' : 'orders'
      if (currentPage() !== nextPage) {
        // pushState preserves Back/Forward without a second refresh via hashchange.
        window.history.pushState(null, '', '#' + nextPage)
        showPage(nextPage)
      }
      setMessage(method === 'bnpl' ? 'Покупка оформлена частями. Первый платёж уже списан.' : 'Покупка оплачена')
      await refresh()
    })
  }

  function pay(payment: Payment) {
    return run(async () => {
      await mutate('/payments/' + payment.id)
      setMessage('Платёж оплачен')
      await refresh()
    })
  }

  function receiveButton(order?: Order) {
    if (order?.delivery_status !== 'ready') return null
    return <button className="button primary small receive-order" disabled={pending}
      onClick={() => void run(async () => {
        await api('/orders/' + order.id + '/receive', 'POST')
        await refresh()
        setCompletedOrders(true)
        setMessage('Получение заказа №' + order.id + ' подтверждено')
      })}>Подтвердить получение</button>
  }

  function repay(order: Order) {
    return run(async () => {
      await mutate('/orders/' + order.id + '/repay')
      setMessage('Рассрочка погашена')
      await refresh()
    })
  }

  function topup(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const amount = Math.round(Number(new FormData(event.currentTarget).get('amount')) * 100)
    return run(async () => {
      await mutate('/wallet/top-up', { amount })
      setModal(null)
      setMessage('Баланс пополнен')
      await refresh()
    })
  }

  const feed = useMemo(() => diverseProducts(products), [products])
  const visible = useMemo(() => {
    const query = search.trim().toLocaleLowerCase('ru')
    const items = page === 'catalog' ? feed.filter(p => (!category || p.category === category)
      && `${p.name} ${p.category} ${p.detail}`.toLocaleLowerCase('ru').includes(query)) : feed
    if (sort === 'popular') return items
    return [...items].sort((a, b) => sort === 'asc' ? a.price - b.price : b.price - a.price)
  }, [feed, page, category, search, sort])
  const cart = products.filter((p) => selections.cart.includes(p.id))
  const cartTotal = cart.reduce((sum, p) => sum + p.price, 0)
  const selectedProduct = products.find((p) => page === 'product/' + p.id)
  const hasExpenses = overview && Object.values(overview.categories).some(amount => amount > 0)
  const unread = unreadNotices.length
  const protectedPage = ['orders', 'installments', 'payments', 'finance', 'settings', 'notices', 'cart', 'favorite'].includes(page)
  const heading = sections.find(([section]) => section === page)?.[1] ??
    ({ orders: 'Заказы', catalog: 'Каталог', notices: 'Уведомления', favorite: 'Избранное', cart: 'Корзина', settings: 'Профиль' } as Record<string, string>)[page]
  const today = overview?.today ?? todayIso()
  const productById = (id: number) => products.find((p) => p.id === id)
  const orderTitle = (order: Order) => order.items.map((item) => item.name).join(', ')
  const orderPayments = (orderId: number) => overview?.payments.filter(p => p.order_id === orderId) ?? []
  const isSummary = financeTab === 'Обзор'
  const overdueCount = overview?.payments.filter((p) => p.status === 'overdue').length ?? 0

  function previewParts(amounts: number[], dates?: string[]): Part[] {
    return amounts.map((amount, index) => ({
      amount, due: dates?.[index] ?? addDays(today, index * 7), status: 'draft', caption: partCaption(index),
    }))
  }

  function resetCatalog(nextCategory = '') { setCategory(nextCategory); setSearch(''); setCategoriesOpen(false); go('catalog') }

  function productCard(product: Product) {
    const favorite = selections.favorite.includes(product.id)
    const inCart = selections.cart.includes(product.id)
    return <article className={product.card ? 'product' : 'product everyday'} key={product.id}>
      <a className="product-visual" href={'#product/' + product.id} tabIndex={-1} aria-hidden="true"><ProductImage product={product} /></a>
      <button className={`icon favorite ${favorite ? 'selected' : ''}`} aria-pressed={favorite} aria-label={`В избранное: ${product.name}`} disabled={pending} onClick={e => toggleFavorite(product.id, e.currentTarget)}><Heart size={18} /></button>
      <div className="product-body">
        <strong className="price">{money(product.price)}</strong>
        <button className="split" onClick={() => checkout([product])} aria-label={`Оплатить частями: ${product.count} платежа по ${money(product.first)}`}>
          <i className="parts-mark" aria-hidden="true" />{product.count} × {money(product.first)}
        </button>
        <a className="product-name" href={'#product/' + product.id}>{product.name}</a>
        {inCart ? <a className="cart-button selected" href="#cart" aria-label={`В корзине: ${product.name}. Открыть корзину`}><Check /></a>
          : <button className="cart-button" disabled={pending} aria-label={`Добавить в корзину: ${product.name}`} onClick={() => toggleCart(product)}><ShoppingCart /></button>}
      </div>
    </article>
  }

  function paymentRow(payment: Payment, actions = true) {
    const order = overview?.orders.find((o) => o.id === payment.order_id)
    const first = order && productById(order.items[0]?.id)
    const date = new Date(payment.due + 'T12:00:00')
    return <div className={`pay-row ${payment.status}`} key={payment.id}>
      <time className="pay-date" dateTime={payment.due}><b>{date.getDate()}</b><small>{date.toLocaleDateString('ru-RU', { month: 'short' }).replace('.', '')}</small></time>
      {first && <ProductImage product={first} className="thumb" />}
      <div className="pay-main"><strong>{order ? orderTitle(order) : 'Рассрочка'}</strong><small>Платёж {payment.number} из {order ? orderPayments(order.id).length : 4}</small></div>
      <div className="pay-end"><strong>{money(payment.amount)}</strong><span className={`status ${payment.status}`}>{statusLabels[payment.status]}</span></div>
      {actions && payment.status !== 'paid' && <button className={`button ${payment.status === 'overdue' ? 'danger' : 'ghost'} small`} disabled={pending} onClick={() => void pay(payment)}>Оплатить</button>}
    </div>
  }

  function installmentCard(order: Order) {
    const rows = orderPayments(order.id)
    const next = rows.find((p) => p.status !== 'paid')
    const done = order.paid >= order.total
    const first = productById(order.items[0]?.id)
    return <article className={`plan ${done ? 'done' : ''}`} key={order.id}>
      <header className="plan-head">
        {first && <ProductImage product={first} className="thumb large" />}
        <div><h3>{orderTitle(order)}</h3><p className="muted">Оформлена {day(order.day)}</p></div>
        <div className="plan-total"><strong>{money(order.total)}</strong><small>{done ? 'Погашена' : `Осталось ${money(order.total - order.paid)}`}</small></div>
      </header>
      <Ribbon parts={rows} label={`График платежей: ${orderTitle(order)}`} />
      {!done && <div className="plan-actions">
        {next && <button className={`button ${next.status === 'overdue' ? 'danger' : 'primary'}`} disabled={pending} onClick={() => void pay(next)}>
          {next.status === 'overdue' ? 'Оплатить просроченный' : 'Оплатить следующий'}, {money(next.amount)}</button>}
        <button className="button ghost" disabled={pending} onClick={() => void repay(order)}>Погасить всё, {money(order.total - order.paid)}</button>
      </div>}
    </article>
  }

  function analyticsChart() {
    if (!overview?.months.length) return <p className="muted">График появится после первой операции.</p>
    const max = Math.max(1, ...overview.months.flatMap((month) => [month.income, month.expenses]))
    if (overview.months.length === 1) {
      const row = overview.months[0]
      return <>
        <p className="period">{new Date(row.month + '-01T12:00:00').toLocaleDateString('ru-RU', { month: 'long', year: 'numeric' })}</p>
        <ul className="bars">
          <li>Доходы<b>{money(row.income)}</b><i style={{ width: `${row.income / max * 100}%` }} /></li>
          <li className="spent">Расходы<b>{money(row.expenses)}</b><i style={{ width: `${row.expenses / max * 100}%` }} /></li>
        </ul>
      </>
    }
    return <><div className="chart-legend"><span className="income">Доходы</span><span className="expense">Расходы</span></div>
      <div className="chart">{overview.months.map((month, index) => <div className="chart-item" key={month.month}>
        <div className="bar-pair" role="img" aria-label={`${month.month}: доходы ${money(month.income)}, расходы ${money(month.expenses)}`}>
          <i title={money(month.income)} style={{ height: `${month.income / max * 100}%`, animationDelay: `${index * 20}ms` }} />
          <i title={money(month.expenses)} style={{ height: `${month.expenses / max * 100}%`, animationDelay: `${index * 20 + 10}ms` }} />
        </div><small>{new Date(month.month + '-01T12:00:00').toLocaleDateString('ru-RU', { month: 'short' }).replace('.', '')}</small>
      </div>)}</div>
      <dl className="chart-numbers">{overview.months.map(month =>
        <div key={month.month}><dt>{new Date(month.month + '-01T12:00:00').toLocaleDateString('ru-RU', { month: 'short', year: 'numeric' })}</dt>
          <dd aria-label={`Доходы ${money(month.income)}`}>+{money(month.income)}</dd>
          <dd aria-label={`Расходы ${money(month.expenses)}`}>−{money(month.expenses)}</dd>
        </div>)}</dl></>
  }

  function emptyState(icon: typeof Package, text: string, action?: { label: string; onClick: () => void }) {
    const Icon = icon
    return <div className="empty"><Icon size={30} strokeWidth={1.6} /><p>{text}</p>{action && <button className="button primary" onClick={action.onClick}>{action.label}</button>}</div>
  }

  return <>
    <header className="top">
      <div className="wrapper top-inner">
        <a className="logo" href="#home" aria-label="Partly, главная"><Logo /></a>
        <button className="category-toggle" aria-haspopup="dialog" aria-controls="market-categories" aria-expanded={categoriesOpen}
          onClick={() => setCategoriesOpen(!categoriesOpen)}><Grid2X2 size={18} /><span>Каталог</span></button>
        <form className="search" role="search" onSubmit={(event) => { event.preventDefault(); setCategory(''); go('catalog') }}>
          <input type="search" aria-label="Поиск товаров" placeholder="Поиск по Partly" value={search} onChange={(event) => {
            setSearch(event.target.value); setCategory(''); if (page !== 'catalog' && event.target.value) go('catalog')
          }} />
          <button type="submit" aria-label="Найти товары"><Search size={20} /></button>
        </form>
        <div className="top-actions">
          <a className="top-shortcut desktop-shortcut" href="#orders" aria-current={page === 'orders' ? 'page' : undefined}><Package size={20} /><span>Заказы</span></a>
          <a className="top-shortcut" href="#favorite" aria-current={page === 'favorite' ? 'page' : undefined} aria-label="Избранное"><Heart size={20} /><span>Избранное</span></a>
          <a className="top-shortcut counted desktop-shortcut" href="#cart" aria-current={page === 'cart' ? 'page' : undefined} aria-label={`Корзина, товаров: ${cart.length}`}><ShoppingBag size={20} /><span>Корзина</span>{cart.length > 0 && <span className="count-badge">{cart.length}</span>}</a>
          <a className="top-shortcut counted" href="#notices" aria-current={page === 'notices' ? 'page' : undefined} aria-label={`Уведомления, непрочитанных: ${unread}`}><Bell size={20} /><span>Уведомления</span>{unread > 0 && <span className="count-badge">{unread}</span>}</a>
          {user ? <a className="top-shortcut desktop-shortcut" href="#settings" aria-current={page === 'settings' ? 'page' : undefined} aria-label="Профиль"><UserRound size={20} /><span>Профиль</span></a>
            : <button className="top-shortcut desktop-shortcut" onClick={() => setModal('account')}><UserRound size={20} /><span>Войти</span></button>}
        </div>
      </div>
    </header>
    {categoriesOpen && <Categories categories={categories} current={category} onPick={resetCatalog} close={() => setCategoriesOpen(false)} />}

    <div className="wrapper workspace">
      <aside className="side">
      <nav className="nav" aria-label="Основная навигация"><div className="nav-inner">
        {sections.map(([key, title, Icon]) => <a key={key} className={key === 'home' || key === 'finance' ? undefined : 'desktop-nav'} href={'#' + key}
          aria-current={page === key || (key === 'home' && (page === 'catalog' || selectedProduct)) ? 'page' : undefined} aria-label={key === 'finance' ? title : undefined}>
          <Icon size={18} /><span className={key === 'finance' || key === 'home' ? 'desktop-title' : undefined}>{title}</span>
          {key === 'home' && <span className="mobile-title">Главная</span>}
          {key === 'finance' && <span className="mobile-title">Финансы{overdueCount > 0 && <em className="nav-alert" aria-label="Есть просрочка" />}</span>}
          {key === 'payments' && overdueCount > 0 && <em className="nav-alert" aria-label="Есть просрочка" />}</a>)}
        <button className="mobile-nav mobile-categories" aria-controls="market-categories" aria-haspopup="dialog" aria-expanded={categoriesOpen} onClick={() => setCategoriesOpen(!categoriesOpen)}><Grid2X2 size={18} /><span>Категории</span></button>
        <a className="mobile-nav mobile-cart counted" href="#cart" aria-current={page === 'cart' ? 'page' : undefined}><ShoppingBag size={18} /><span>Корзина</span>{cart.length > 0 && <b className="count-badge">{cart.length}</b>}</a>
        <a className="mobile-nav mobile-profile" href="#settings" aria-current={page === 'settings' ? 'page' : undefined}><UserRound size={18} /><span>Профиль</span></a>
      </div></nav>
      {(page === 'home' || page === 'catalog') && <div className="browse" aria-label="Разделы каталога">
        <h2>Категории</h2>
        {categories.slice(0, 8).map(name => {
          const Icon = categoryIcons[name] ?? Package
          return <button key={name} aria-pressed={name === category} onClick={() => resetCatalog(name)}>
            <Icon size={18} />{name}
          </button>
        })}
        <button className="browse-more" onClick={() => setCategoriesOpen(true)}>Все категории <ChevronRight size={17} /></button>
      </div>}
      </aside>

    <main key={page} className={`main page-${selectedProduct ? 'product' : page}`}>
      {message && <p className="toast" role="status"><CircleCheck size={18} />{message}</p>}
      {error && !modal && <p className="error" role="alert"><CircleAlert size={18} />{error}</p>}
      {loading && <p className="muted loading" role="status">Загружаем Partly…</p>}

      {(page === 'home' || page === 'catalog') && !loading && <section aria-labelledby="market-title">
        <div className="market-bar">
          <h1 id="market-title">{category || (search.trim() ? `Поиск «${search}»` : 'Все товары')} <span>{visible.length}</span></h1>
          {(category || search.trim()) && <button className="filter-reset" onClick={() => resetCatalog()}><X size={15} />Сбросить</button>}
          <SortMenu value={sort} onChange={setSort} />
        </div>
        {!category && !search.trim() && <div className="mobile-filters">
          {categories.slice(0, 6).map(name => {
            const Icon = categoryIcons[name] ?? Package
            return <button key={name} onClick={() => resetCatalog(name)}><Icon size={16} />{name}</button>
          })}
        </div>}
        {page === 'catalog' && !visible.length && emptyState(Search, 'Ничего не нашлось. Попробуйте другое слово или выберите все товары.', { label: 'Показать все товары', onClick: () => resetCatalog() })}
        <div className="products">{visible.map(productCard)}</div>
      </section>}

      {selectedProduct && <>
        <a className="link back" href="#catalog"><ArrowLeft size={17} />К каталогу</a>
        <article className={selectedProduct.card ? 'detail' : 'detail everyday-detail'}>
          <ProductImage product={selectedProduct} className="detail-image" />
          <div className="detail-body">
            <p className="product-category">{selectedProduct.category}</p>
            <h1>{selectedProduct.name}</h1>
            <p className="detail-spec">{selectedProduct.detail}</p>
            {selectedProduct.card && <p className="muted">Оценка {selectedProduct.card.rating.toFixed(1).replace('.', ',')} / 5 · {selectedProduct.card.review_count} {plural(selectedProduct.card.review_count, 'отзыв', 'отзыва', 'отзывов')} · Остаток по карточке {selectedProduct.card.stock} шт.</p>}
            <strong className="detail-price">{money(selectedProduct.price)}</strong>
            <div className="detail-split">
              <p><b>{selectedProduct.count} платежа по {money(selectedProduct.first)}</b> без переплаты. Первый платёж при покупке, остальные раз в неделю.</p>
              <Ribbon parts={previewParts(splitAmounts(selectedProduct.price, selectedProduct.count))} />
            </div>
            <div className="detail-actions">
              <button className="button primary large" onClick={() => checkout([selectedProduct])}>Купить</button>
              {cart.some((p) => p.id === selectedProduct.id)
                ? <a className="button ghost large" href="#cart">В корзину</a>
                : <button className="button ghost large" disabled={pending} onClick={() => toggleCart(selectedProduct)}>Добавить в корзину</button>}
              <button className={`icon favorite-inline ${selections.favorite.includes(selectedProduct.id) ? 'selected' : ''}`} aria-pressed={selections.favorite.includes(selectedProduct.id)} aria-label="В избранное" disabled={pending} onClick={e => toggleFavorite(selectedProduct.id, e.currentTarget)}><Heart size={20} /></button>
            </div>
            <p className="muted fine">Partly проверит лимит до списания первого платежа.</p>
            {selectedProduct.card && <section>
              <h2>Характеристики</h2>
              <ul>{selectedProduct.card.specifications.map((specification) => <li key={specification}>{specification}</li>)}</ul>
            </section>}
          </div>
        </article>
      </>}

      {protectedPage && <>
        <div className="page-heading"><h1>{heading}</h1>
          {user && page === 'cart' && cart.length > 0 && <button className="link clear-cart" disabled={pending}
            onClick={() => { setError(''); setModal('clear') }}><Trash2 size={16} />Очистить корзину</button>}
          {overview && page === 'payments' && <p className="muted">Осталось оплатить {money(overview.debt)}</p>}
          {overview && page === 'installments' && <p className="muted">Лимит для новых покупок {money(overview.limit)}</p>}
        </div>
        {!user && !loading && emptyState(UserRound, 'Войдите, чтобы открыть этот раздел.', { label: 'Войти', onClick: () => setModal('account') })}
        {user && page === 'favorite' && <>{!selections.favorite.length && emptyState(Heart, 'Здесь появятся товары, отмеченные сердцем.', { label: 'Начать покупки', onClick: () => resetCatalog() })}<div className="products">{products.filter((p) => selections.favorite.includes(p.id)).map(productCard)}</div></>}
        {user && page === 'cart' && <>{cart.length ? <div className="cart">
          <div className="card cart-list">{cart.map((p) => <div className="cart-row" key={p.id}>
            <ProductImage product={p} className="thumb large" />
            <div><a href={'#product/' + p.id}><strong>{p.name}</strong></a><small className="muted">{p.category}</small></div>
            <strong>{money(p.price)}</strong>
            <button className="icon remove-item" disabled={pending} aria-label={`Удалить из корзины: ${p.name}`} onClick={() => toggleCart(p)}><X size={19} /></button>
          </div>)}</div>
          <aside className="card cart-summary">
            <span className="muted">{cart.length} {plural(cart.length, 'товар', 'товара', 'товаров')}</span>
            <strong className="cart-sum">{money(cartTotal)}</strong>
            <p className="muted">Частями без переплаты</p>
            <Ribbon parts={previewParts(splitAmounts(cartTotal, 4))} />
            <button className="button primary block large" disabled={pending} onClick={() => checkout(cart)}>Оформить заказ</button>
          </aside>
        </div> : emptyState(ShoppingBag, 'В корзине пока пусто.', { label: 'Начать покупки', onClick: () => resetCatalog() })}</>}

        {overview && page === 'installments' && (() => {
          const plans = overview.orders.filter((o) => o.method === 'bnpl')
          const open = plans.filter((o) => o.paid < o.total), closed = plans.filter((o) => o.paid >= o.total)
          return plans.length ? <>
            <div className="plans">{open.map(installmentCard)}</div>
            {closed.length > 0 && <><h2 className="subheading">Погашенные</h2><div className="plans">{closed.map(installmentCard)}</div></>}
          </> : emptyState(Layers, 'Рассрочек пока нет. Выберите товар и оплатите его частями.', { label: 'Начать покупки', onClick: () => resetCatalog() })
        })()}

        {overview && page === 'orders' && (overview.orders.length ? <div className="card">
          <div className="tabs order-tabs" role="group" aria-label="Состояние заказов">
            {[false, true].map(done => <button key={String(done)} aria-pressed={completedOrders === done}
              onClick={() => setCompletedOrders(done)}>{done ? 'Завершённые' : 'Активные'} · {overview.orders.filter(o => o.completed === done).length}</button>)}
          </div>
          {!overview.orders.some(o => o.completed === completedOrders) &&
            <p className="muted">{completedOrders ? 'Полученные заказы появятся здесь.' : 'Активных заказов нет.'}</p>}
          {overview.orders.filter(o => o.completed === completedOrders).map((order) => {
          const first = productById(order.items[0]?.id)
          return <div className="order-row" key={order.id}>
            {first && <ProductImage product={first} className="thumb large" />}
            <div><strong>{orderTitle(order)}</strong><small>Заказ №{order.id} от {day(order.day)}</small>
              <small><b>{deliveryLabels[order.delivery_status]}</b>
                {order.received_on ? ' · ' + day(order.received_on) : order.delivery_status !== 'ready' && ' · Привезём ' + day(order.ready_on)}</small>
            </div>
            <span className={`tag ${order.method}`}>{order.method === 'bnpl' ? 'Частями' : 'Сразу'}</span>
            <strong className="order-sum">{money(order.total)}</strong>
            {receiveButton(order)}
          </div>
        })}</div> : emptyState(Package, 'Покупок пока нет.', { label: 'Начать покупки', onClick: () => resetCatalog() }))}

        {overview && page === 'payments' && (overview.payments.length ? <div className="timeline">
          {(['overdue', 'upcoming', 'paid'] as const).map((status) => {
            const rows = overview.payments.filter((p) => p.status === status)
            if (!rows.length) return null
            return <section key={status} className={`card group-${status}`}>
              <h2>{status === 'overdue' ? 'Просрочено' : status === 'upcoming' ? 'По графику' : 'Оплачено'}</h2>
              {status === 'overdue' && <p className="overdue-note">При активной просрочке лимит равен нулю. Пополните баланс и погасите платёж, чтобы лимит пересчитался.</p>}
              {rows.map((p) => paymentRow(p))}
            </section>
          })}
        </div> : emptyState(CalendarClock, 'Платежей пока нет.', { label: 'Начать покупки', onClick: () => resetCatalog() }))}

        {overview && page === 'finance' && <div className="analytics">
          <div className="tabs span-2" role="group" aria-label="Разделы финансов">
            {['Обзор', 'Операции', 'Календарь', 'Аналитика'].map(tab =>
              <button key={tab} aria-pressed={financeTab === tab} onClick={() => setFinanceTab(tab)}>{tab}</button>)}
          </div>
          {isSummary && <>
            <section className="accounts">
              <div className="wallet">
                <span><Wallet size={19} />Виртуальный баланс</span>
                <strong key={overview.balance}>{money(overview.balance)}</strong>
                <button className="button" onClick={() => { setError(''); setModal('topup') }}><Plus size={18} />Пополнить</button>
              </div>
              <div className="credit">
                <button onClick={() => setModal('limit')}>
                  <span><CreditCard />Лимит частями</span><strong>{money(overview.limit)}</strong>
                  <small>Расчёт лимита <ChevronRight size={15} /></small>
                </button>
                <a href="#installments">
                  <span><Layers />Долг по рассрочкам</span><strong>{money(overview.debt)}</strong>
                  <small>Мои рассрочки <ChevronRight size={15} /></small>
                </a>
              </div>
            </section>
            <Forecast forecast={overview.forecast} />
            <section className="card span-2 nearest">
              <div className="section-heading"><h2>{overdueCount ? 'Просрочено' : 'Ближайший платёж'}</h2><a className="link" href="#payments">Все платежи <ChevronRight size={16} /></a></div>
              {overview.next_payment ? <>
                {paymentRow(overview.next_payment)}
                <Ribbon parts={orderPayments(overview.next_payment.order_id)} />
              </> : <p className="muted">Предстоящих платежей нет</p>}
            </section>
          </>}
          {financeTab !== 'Аналитика' && <FinancialProfile key={overview.today} overview={overview} refreshed={refresh} tab={financeTab}
            openTab={tab => { setFinanceTab(tab); window.scrollTo(0, 0) }} />}
          {financeTab === 'Аналитика' && <>
            <section className={hasExpenses ? 'card' : 'card span-2'}><h2>Доходы и расходы</h2>{analyticsChart()}</section>
            {hasExpenses && <Spending categories={overview.categories} />}
          </>}
        </div>}

        {overview && page === 'notices' && (overview.notices.length ? <div className="card">
          {overview.notices.map((notice) => <div className={`notice ${notice.read || notice.id <= readThrough ? '' : 'unread'}`} key={notice.id}>
            <span className="notice-icon">{notice.kind === 'delivery_ready' ? <Package size={19} /> : <Bot size={19} />}</span>
            <div><p>{notice.text}</p><small className="muted">{day(notice.day)}<span className={`source ${notice.mode}`}>{notice.kind === 'delivery_ready' ? 'Partly' : mode(notice.mode)}</span></small>
              {notice.kind === 'delivery_ready' && receiveButton(overview.orders.find(o => o.id === notice.order_id))}
            </div>
          </div>)}
        </div> : emptyState(Bell, 'Напоминания о платежах появятся здесь.')) }

        {user && page === 'settings' && <div className="settings">
          <section className="card profile">
            <span className="avatar big"><AvatarMark name={user.name} /></span>
            <div><h2>{user.name}</h2><p className="muted">{user.is_demo ? 'Демонстрационный профиль' : user.email}</p></div>
          </section>
          <section className="card">
            <h2><img className="aisha-logo" src="/aisha.jpg" width="44" height="44" alt="Аиша" /> Напоминания в Telegram</h2>
            <p className="muted">{user.telegram_linked ? 'Аиша подключена. Напоминания о платежах приходят в Telegram и остаются в Partly.'
              : telegramEnabled ? 'Подключите Аишу, чтобы получать напоминания о платежах в Telegram.'
              : 'Бот отключён на этом сервере. Напоминания о платежах доступны в Partly.'}</p>
            {personalSync && <p className="muted">При подключении синхронизируются личная история, расходы, доходы и подписки. Групповые бюджеты остаются в Аише. Подтверждённые операции меняют виртуальный баланс и лимит.</p>}
            <div className="row-actions">
              {user.telegram_linked ? <button className="button ghost" disabled={pending} onClick={() => void run(async () => {
                await api('/telegram/link', 'DELETE'); setTelegramLink(''); setUser(await api<User>('/me'))
              })}>Отключить Telegram</button> : <button className="button primary" disabled={pending || !telegramEnabled} onClick={() => void run(async () => {
                setTelegramLink((await api<{ url: string }>('/telegram/link', 'POST')).url)
              })}>Подключить Telegram</button>}
              {telegramLink && !user.telegram_linked && <>
                <a className="button dark" href={telegramLink} target="_blank" rel="noreferrer">Открыть бота</a>
                <button className="link" disabled={pending} onClick={() => void run(async () => { setUser(await api<User>('/me')) })}>Проверить подключение</button>
              </>}
            </div>
          </section>
          <section className="card profile-links">
            <a className="button ghost" href="#orders"><Package size={17} />Заказы</a>
            <a className="button ghost" href="#finance"><Wallet size={17} />Partly Финансы</a>
            <a className="button ghost" href="#installments"><Layers size={17} />Рассрочки</a>
            <a className="button ghost" href="#payments"><CreditCard size={17} />Платежи</a>
          </section>
          <section className="row-actions secondary-actions">
            <a className="link" href="#admin"><SlidersHorizontal size={17} />Панель тестирования</a>
            <button className="link" disabled={pending} onClick={() => void run(async () => {
              await api('/auth/logout', 'POST')
              refreshVersion.current++
              setReadThrough(0)
              favoriteRequests.current = new Set()
              refreshVersion.current++
              setUser(null); setOverview(null); setSelections(emptySelections); setTelegramLink(''); go('home')
            })}><LogOut size={17} />Выйти</button>
          </section>
        </div>}
      </>}

      {page === 'admin' && user && <Admin user={user} changed={() => void refresh().catch(() => undefined)} />}
      {page === 'admin' && !user && !loading && <>
        <div className="page-heading"><h1>Панель тестирования</h1></div>
        {emptyState(SlidersHorizontal, 'Войдите, чтобы управлять временем и балансом.', { label: 'Войти', onClick: () => setModal('account') })}
      </>}
      {!loading && ((page.startsWith('product/') && !selectedProduct) || (!heading && !selectedProduct && !['home', 'admin'].includes(page))) &&
        emptyState(Search, 'Такой страницы нет.', { label: 'Начать покупки', onClick: () => resetCatalog() })}
    </main>
    </div>

    <footer className="footer"><div className="wrapper footer-inner">
      <span className="logo small"><Logo /></span>
      <p>Прототип сервиса оплаты частями команды «6 Колец» по кейсу Сбера. Все средства и покупки в песочнице виртуальные.</p>
      <a className="link" href="#finance" onClick={(event) => { if (overview) { event.preventDefault(); setModal('limit') } }}>Как считается лимит</a>
    </div></footer>

    {modal === 'limit' && overview && <Modal title="Из чего состоит лимит" close={() => setModal(null)}>
      <LimitChain overview={overview} />
    </Modal>}
    {modal === 'clear' && <Modal title="Очистить корзину?" close={() => { if (!pending) { setModal(null); setError('') } }}>
      <p>В корзине {cart.length} {plural(cart.length, 'товар', 'товара', 'товаров')}. Избранное сохранится.</p>
      <div className="row-actions">
        <button className="button ghost" disabled={pending} onClick={() => { setModal(null); setError('') }}>Отмена</button>
        <button className="button danger" disabled={pending} onClick={() => void run(async () => {
          await api('/selections/cart', 'DELETE')
          selectionVersion.current.cart++
          setSelections(prev => ({ ...prev, cart: [] }))
          setModal(null)
        })}>Очистить</button>
      </div>
      {error && <p className="error" role="alert">{error}</p>}
    </Modal>}
    {modal && modal !== 'limit' && modal !== 'clear' && <Modal key={modal} wide={modal === 'checkout'} title={modal === 'account' ? 'Аккаунт Partly' : modal === 'topup' ? 'Пополнить баланс' : 'Оформление покупки'} close={() => { setModal(null); setError('') }}>
      {modal === 'account' && <AccountForm demo={demo} onUser={async (account) => { setUser(account); setModal(null); await refresh() }} />}
      {modal === 'topup' && <form className="form topup" onSubmit={topup}>
        {overview && <p>Сейчас на балансе <strong>{money(overview.balance)}</strong></p>}
        <p className="muted">Виртуальные рубли зачисляются сразу. Ими можно оплатить покупку или платёж по рассрочке.</p>
        <label>Сумма, ₽<input name="amount" type="number" min="0.01" max="1000000" step="0.01" required autoFocus /></label>
        <div className="quick">{[1000, 5000, 10000].map((value) => <button type="button" key={value} onClick={(event) => {
          const input = event.currentTarget.form?.elements.namedItem('amount') as HTMLInputElement | null
          if (input) input.value = String(value)
        }}>{money(value * 100)}</button>)}</div>
        <button className="button primary block large" disabled={pending}>Пополнить</button>
      </form>}
      {modal === 'checkout' && (() => {
        const total = basket.reduce((sum, p) => sum + p.price, 0)
        const count = basket[0]?.count ?? 4
        const amounts = decision?.amounts.length ? decision.amounts : splitAmounts(total, count)
        const remaining = (decision?.total ?? total) - amounts[0]
        const items = <div className="checkout-items">
          {basket.map((p) => <div className="cart-row" key={p.id}>
            <ProductImage product={p} className="thumb" />
            <div><strong>{p.name}</strong><small className="muted">{p.category}</small></div>
            <strong>{money(p.price)}</strong>
          </div>)}
        </div>
        return <div className="checkout">
          {basket.length > 2
            ? <details><summary>Состав заказа · {basket.length} {plural(basket.length, 'товар', 'товара', 'товаров')}</summary>{items}</details>
            : items}
          {(!decision || decision.approved) && <>
            <div className="checkout-total"><span>Итого</span><strong>{money(total)}</strong></div>
            <section className="schedule">
              <h3><i className="parts-mark" aria-hidden="true" />Частями без переплаты</h3>
              <Ribbon parts={previewParts(amounts, decision?.dates)} />
              {overview && <dl className="conditions">
                <div><dt>Доступный лимит</dt><dd>{money(decision?.limit ?? overview.limit)}</dd></div>
                <div><dt>Текущий долг</dt><dd>{money(overview.debt)}</dd></div>
              </dl>}
            </section>
          </>}
          {!decision && <div className="choice">
            <button className="option" disabled={pending} onClick={() => void quote()}>
              <Layers size={22} /><span><b>Проверить оплату частями</b><small>Узнать решение без списания денег</small></span>
            </button>
            <button className="option" disabled={pending} onClick={() => void purchase('wallet')}>
              <Wallet size={22} /><span><b>Оплатить сразу · {money(total)}</b><small>Спишем всю сумму с баланса{overview ? `, на нём ${money(overview.balance)}` : ''}</small></span>
            </button>
            {pending && <p className="muted thinking" role="status">Обрабатываем запрос…</p>}
          </div>}
          {decision && <div className={`verdict ${decision.approved ? 'approved' : 'declined'}`} aria-live="polite">
            <div className="verdict-head">{decision.approved ? <CircleCheck size={24} /> : <CircleAlert size={24} />}<strong>{decision.approved ? 'Одобрено' : 'Не одобрено'}</strong>
              <span className={`source ${decision.mode}`}>{decision.mode === 'gigachat' ? 'Объяснение GigaChat' : 'Шаблонный режим'}</span></div>
            <p className="verdict-text">{decision.text}</p>
            {decision.approved ? <>
              <div className="meter" role="img" aria-label={`Сумма после первого платежа ${money(remaining)} при лимите ${money(decision.limit)}`}>
                <div className="meter-track"><i style={{ width: `${Math.min(100, decision.limit ? remaining / decision.limit * 100 : 100)}%` }} /></div>
                <div className="meter-legend"><span>В рассрочку {money(remaining)}</span><span>Лимит {money(decision.limit)}</span></div>
              </div>
              {decision.limit_text && decision.limit_text !== decision.text && <p className="verdict-limit">{decision.limit_text}</p>}
            </> : <>
              <dl className="receipt">
                <div><dt>{basket.length === 1 ? 'Стоимость товара' : 'Стоимость заказа'}</dt><dd>{money(decision.total)}</dd></div>
                <div><dt>Первый взнос</dt><dd>{money(amounts[0])}</dd></div>
                <div><dt>Остаток к оплате частями</dt><dd>{money(remaining)}</dd></div>
                <div><dt>Доступный лимит</dt><dd>{money(decision.limit)}</dd></div>
                <div className={remaining > decision.limit ? 'negative' : ''}><dt>Превышение лимита</dt><dd>{money(Math.max(0, remaining - decision.limit))}</dd></div>
              </dl>
              <p className="muted fine">Сравниваем с лимитом только остаток после первого взноса. Деньги не списаны.</p>
              <details className="calculation"><summary>Подробнее о расчёте</summary>
                <Ribbon parts={previewParts(amounts, decision.dates)} label="Запрошенный график" />
                {overview && <p>Текущий долг {money(overview.debt)}</p>}
                {decision.limit_text && decision.limit_text !== decision.text && <p>{decision.limit_text}</p>}
              </details>
            </>}
            {decision.approved && <button className="button primary block large" disabled={pending} onClick={() => void purchase('bnpl')}>Оформить частями · сегодня {money(decision.amounts[0] ?? 0)}</button>}
            {!decision.approved && <div className="row-actions">
              <button className="button primary" onClick={() => { setError(''); setModal('topup') }}>Пополнить баланс</button>
              <button className="button ghost" disabled={pending} onClick={() => void purchase('wallet')}>Оплатить сразу · {money(total)}</button>
            </div>}
            {decision.id && <div className="clarity" role="group" aria-label="Насколько понятно объяснение">
              <span>{rating ? 'Спасибо, оценка учтена' : 'Насколько понятно объяснение?'}</span>
              <div className="clarity-scale">{[1, 2, 3, 4, 5].map((score) => <button key={score} type="button" aria-pressed={rating === score}
                className={rating === score ? 'active' : ''} onClick={() => rate(score)}>{score}</button>)}</div>
              <small className="muted">1 — непонятно, 5 — всё ясно</small>
            </div>}
          </div>}
        </div>
      })()}
      {error && <p className="error modal-error" role="alert"><CircleAlert size={18} />{error}</p>}
    </Modal>}
  </>
}
