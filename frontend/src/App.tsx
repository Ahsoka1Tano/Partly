import {
  ArrowLeft, Backpack, Bell, Bot, CalendarClock, ChartNoAxesColumn, ChevronRight, CircleAlert, CircleCheck,
  Grid2X2, Headphones, Heart, House, Keyboard, Laptop, Layers, LogOut, NotebookPen, Package, Plus, Search,
  Send, Shirt, ShieldCheck, ShoppingBag, SlidersHorizontal, Smartphone, Speaker, UserRound, Wallet, CreditCard,
} from 'lucide-react'
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { api, ApiError, day, ledgerLabels, mode, money, type Decision, type Order, type Overview, type Payment, type Product, type Selections, type User } from './api'
import { Admin } from './Admin'
import { addDays, LimitChain, Logo, Modal, ProductImage, Ribbon, statusLabels, type Part } from './ui'

const emptySelections: Selections = { cart: [], favorite: [] }
const sections = [
  ['home', 'Главная', House], ['catalog', 'Маркетплейс', Grid2X2], ['installments', 'Рассрочки', Layers],
  ['payments', 'Платежи', CreditCard], ['orders', 'Покупки', Package], ['analytics', 'Аналитика', ChartNoAxesColumn],
] as const
const categoryIcons: Record<string, typeof Smartphone> = {
  'Смартфоны': Smartphone, 'Ноутбуки и компьютеры': Laptop, 'Наушники': Headphones, 'Компьютерная периферия': Keyboard,
  'Электроника': Speaker, 'Одежда': Shirt, 'Аксессуары': Backpack, 'Товары для учёбы': NotebookPen,
}
const currentPage = () => window.location.hash.slice(1) || 'home'
const go = (page: string) => { window.location.hash = page === 'home' ? '' : page }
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
    {demo && <div className="demo-offer">
      <p>Готовый профиль с доходом 60&nbsp;000&nbsp;₽ и балансом 25&nbsp;000&nbsp;₽. Подходит, чтобы сразу оформить первую покупку частями.</p>
      <button className="button primary block" onClick={() => void submit()} disabled={pending}>Войти в демо-профиль</button>
    </div>}
    <form className="form" onSubmit={submit}>
      {signup && <label>Имя<input name="name" required maxLength={60} autoComplete="name" /></label>}
      <label>Электронная почта<input name="email" type="email" required autoComplete="username" /></label>
      <label>Пароль<input name="password" type="password" minLength={8} required autoComplete={signup ? 'new-password' : 'current-password'} /></label>
      <button className="button dark block" disabled={pending}>{signup ? 'Создать аккаунт' : 'Войти'}</button>
    </form>
    {error && <p className="error" role="alert">{error}</p>}
    <button className="link switch" onClick={() => setSignup(!signup)} disabled={pending}>{signup ? 'У меня уже есть аккаунт' : 'Создать аккаунт'}</button>
  </>
}

export function App() {
  const [page, setPage] = useState(currentPage)
  const [user, setUser] = useState<User | null>(null)
  const [overview, setOverview] = useState<Overview | null>(null)
  const [products, setProducts] = useState<Product[]>([])
  const [categories, setCategories] = useState<string[]>([])
  const [selections, setSelections] = useState(emptySelections)
  const [search, setSearch] = useState('')
  const [category, setCategory] = useState('')
  const [sort, setSort] = useState('popular')
  const [demo, setDemo] = useState(false)
  const [telegramEnabled, setTelegramEnabled] = useState(false)
  const [telegramLink, setTelegramLink] = useState('')
  const [modal, setModal] = useState<'account' | 'topup' | 'checkout' | null>(null)
  const [basket, setBasket] = useState<Product[]>([])
  const [decision, setDecision] = useState<Decision | null>(null)
  const [rating, setRating] = useState(0)
  const [pending, setPending] = useState(false)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const operation = useRef<{ fingerprint: string; key: string } | null>(null)
  const isPending = useRef(false)

  async function refresh() {
    const [data, selected] = await Promise.all([api<Overview>('/overview'), api<Selections>('/selections')])
    setOverview(data)
    setSelections(selected)
  }

  const signedIn = useRef(false)
  signedIn.current = user !== null
  useEffect(() => {
    // Virtual time can move on the server (admin panel), so each navigation pulls fresh balances.
    const update = () => { setPage(currentPage()); window.scrollTo(0, 0); if (signedIn.current) void refresh().catch(() => undefined) }
    window.addEventListener('hashchange', update)
    return () => window.removeEventListener('hashchange', update)
  }, [])

  useEffect(() => {
    let active = true
    async function load() {
      try {
        const [catalog, config, account] = await Promise.all([
          api<{ categories: string[]; products: Product[] }>('/products'),
          api<{ demo_enabled: boolean; telegram_enabled: boolean }>('/status'),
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

  async function mutate<T>(path: string, data?: unknown) {
    const fingerprint = JSON.stringify([path, data])
    if (operation.current?.fingerprint !== fingerprint) operation.current = { fingerprint, key: crypto.randomUUID() }
    try {
      const result = await api<T>(path, 'POST', data, operation.current.key)
      operation.current = null
      return result
    } catch (problem) {
      if (problem instanceof ApiError && problem.status < 500) operation.current = null
      throw problem
    }
  }

  async function toggle(kind: keyof Selections, product: Product) {
    requireUser(() => void run(async () => {
      const selected = !selections[kind].includes(product.id)
      await api(`/selections/${kind}/${product.id}?selected=${selected}`, 'PUT')
      setSelections((previous) => ({
        ...previous, [kind]: selected ? [...previous[kind], product.id] : previous[kind].filter((id) => id !== product.id),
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
      setMessage(method === 'bnpl' ? 'Покупка оформлена частями. Первый платёж уже списан.' : 'Покупка оплачена')
      go(method === 'bnpl' ? 'installments' : 'orders')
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

  const visible = products.filter((p) => (!category || p.category === category)
    && `${p.name} ${p.category} ${p.detail}`.toLocaleLowerCase('ru').includes(search.trim().toLocaleLowerCase('ru')))
  if (sort !== 'popular') visible.sort((a, b) => sort === 'asc' ? a.price - b.price : b.price - a.price)
  const cart = products.filter((p) => selections.cart.includes(p.id))
  const selectedProduct = products.find((p) => page === 'product/' + p.id)
  const unread = overview?.notices.filter((notice) => !notice.read).length ?? 0
  const protectedPage = ['orders', 'installments', 'payments', 'analytics', 'settings', 'notices', 'cart', 'favorite'].includes(page)
  const heading = sections.find(([section]) => section === page)?.[1] ??
    ({ notices: 'Уведомления', favorite: 'Избранное', cart: 'Корзина', settings: 'Профиль' } as Record<string, string>)[page]
  const today = overview?.today ?? todayIso()
  const featured = products.find((p) => p.name === 'Sonic Studio Max') ?? products[0]
  const productById = (id: number) => products.find((p) => p.id === id)
  const orderTitle = (order: Order) => order.items.map((item) => item.name).join(', ')
  const orderPayments = (order: Order) => overview?.payments.filter((p) => p.order_id === order.id) ?? []
  const overdueCount = overview?.payments.filter((p) => p.status === 'overdue').length ?? 0

  function previewParts(product: Product): Part[] {
    return splitAmounts(product.price, product.count).map((amount, index) => ({
      amount, due: addDays(today, index * 7), status: 'draft', caption: partCaption(index),
    }))
  }

  function resetCatalog(nextCategory = '') { setCategory(nextCategory); setSearch(''); go('catalog') }

  function productCard(product: Product) {
    const favorite = selections.favorite.includes(product.id)
    const inCart = selections.cart.includes(product.id)
    return <article className="product" key={product.id}>
      <a className="product-visual" href={'#product/' + product.id} tabIndex={-1} aria-hidden="true"><ProductImage product={product} /></a>
      <button className={`icon favorite ${favorite ? 'selected' : ''}`} aria-pressed={favorite} aria-label={`В избранное: ${product.name}`} disabled={pending} onClick={() => void toggle('favorite', product)}><Heart size={18} /></button>
      <div className="product-body">
        <strong className="price">{money(product.price)}</strong>
        <button className="split" onClick={() => checkout([product])} aria-label={`Оплатить частями: ${product.count} платежа по ${money(product.first)}`}>
          <Ribbon size="sm" parts={Array.from({ length: product.count }, (_, index) => ({ amount: product.first, status: index === 0 ? 'paid' : 'draft' }))} />
          <span>{product.count} × {money(product.first)}</span>
        </button>
        <a className="product-name" href={'#product/' + product.id}>{product.name}</a>
        <p className="product-category">{product.category}</p>
        {product.card && <small className="muted">Оценка {product.card.rating.toFixed(1).replace('.', ',')} / 5</small>}
        {/* Once the product is in the cart, the button leads to the cart instead of adding it again. */}
        {inCart ? <a className="cart-button selected" href="#cart"><ShoppingBag size={17} />В корзину</a>
          : <button className="cart-button" disabled={pending} onClick={() => void toggle('cart', product)}><Plus size={17} />Добавить</button>}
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
      <div className="pay-main"><strong>{order ? orderTitle(order) : 'Рассрочка'}</strong><small>Платёж {payment.number} из {order ? orderPayments(order).length : 4}</small></div>
      <div className="pay-end"><strong>{money(payment.amount)}</strong><span className={`status ${payment.status}`}>{statusLabels[payment.status]}</span></div>
      {actions && payment.status !== 'paid' && <button className={`button ${payment.status === 'overdue' ? 'danger' : 'ghost'} small`} disabled={pending} onClick={() => void pay(payment)}>Оплатить</button>}
    </div>
  }

  function installmentCard(order: Order) {
    const rows = orderPayments(order)
    const next = rows.find((p) => p.status !== 'paid')
    const done = order.paid >= order.total
    const first = productById(order.items[0]?.id)
    return <article className={`plan ${done ? 'done' : ''}`} key={order.id}>
      <header className="plan-head">
        {first && <ProductImage product={first} className="thumb large" />}
        <div><h3>{orderTitle(order)}</h3><p className="muted">Оформлена {day(order.day)}</p></div>
        <div className="plan-total"><strong>{money(order.total)}</strong><small>{done ? 'Погашена' : `Осталось ${money(order.total - order.paid)}`}</small></div>
      </header>
      <Ribbon size="md" parts={rows.map((p) => ({ amount: p.amount, due: p.due, status: p.status }))} label={`График платежей: ${orderTitle(order)}`} />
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
    return <><div className="chart-legend"><span className="income">Доходы</span><span className="expense">Расходы</span></div>
      <div className="chart">{overview.months.map((month) => <div className="chart-item" key={month.month}>
        <div className="bar-pair" role="img" aria-label={`${month.month}: доходы ${money(month.income)}, расходы ${money(month.expenses)}`}>
          <i title={money(month.income)} style={{ height: `${month.income / max * 100}%` }} />
          <i title={money(month.expenses)} style={{ height: `${month.expenses / max * 100}%` }} />
        </div><small>{new Date(month.month + '-01T12:00:00').toLocaleDateString('ru-RU', { month: 'short' }).replace('.', '')}</small>
      </div>)}</div></>
  }

  function emptyState(icon: typeof Package, text: string, action?: { label: string; onClick: () => void }) {
    const Icon = icon
    return <div className="empty"><Icon size={30} strokeWidth={1.6} /><p>{text}</p>{action && <button className="button primary" onClick={action.onClick}>{action.label}</button>}</div>
  }

  return <>
    <header className="top"><div className="wrapper top-inner">
      <a className="logo" href="#home" aria-label="Partly, главная"><Logo /></a>
      <form className="search" role="search" onSubmit={(event) => { event.preventDefault(); setCategory(''); go('catalog') }}>
        <Search size={19} /><input type="search" aria-label="Поиск товаров" placeholder="Наушники, ноутбук, рюкзак" value={search} onChange={(event) => { setSearch(event.target.value); if (page !== 'catalog' && event.target.value) go('catalog') }} />
      </form>
      <div className="top-actions">
        <a className="icon" href="#favorite" aria-label="Избранное"><Heart size={21} /></a>
        <a className="icon counted" href="#cart" aria-label={`Корзина, товаров: ${cart.length}`}><ShoppingBag size={21} />{cart.length > 0 && <span>{cart.length}</span>}</a>
        <a className="icon" href="#admin" aria-label="Панель управления" aria-current={page === 'admin' ? 'page' : undefined}><SlidersHorizontal size={21} /></a>
        <a className="icon counted" href="#notices" aria-label={`Уведомления, непрочитанных: ${unread}`}><Bell size={21} />{unread > 0 && <span>{unread}</span>}</a>
        {user ? <a className="avatar" href="#settings" aria-label="Профиль">{user.name.slice(0, 1).toUpperCase()}</a>
          : <button className="button dark small" onClick={() => setModal('account')}>Войти</button>}
      </div>
    </div>
      <nav className="nav" aria-label="Основная навигация"><div className="wrapper nav-inner">
        {sections.map(([key, title, Icon]) => <a key={key} href={'#' + key} aria-current={page === key || (key === 'catalog' && page.startsWith('product/')) ? 'page' : undefined}>
          <Icon size={18} /><span>{title}</span>{key === 'payments' && overdueCount > 0 && <em className="nav-alert" aria-label="Есть просрочка" />}</a>)}
      </div></nav>
    </header>

    <main className="wrapper main">
      {message && <p className="toast" role="status"><CircleCheck size={18} />{message}</p>}
      {error && !modal && <p className="error" role="alert"><CircleAlert size={18} />{error}</p>}
      {loading && <p className="muted loading" role="status">Загружаем Partly…</p>}

      {page === 'home' && !loading && <>
        <section className="hero">
          <div className="hero-copy">
            <h1>Покупка сегодня, оплата в&nbsp;четыре шага</h1>
            <p>Partly рассчитывает лимит оплаты частями, объясняет решение и напоминает о платежах. Все средства и покупки в песочнице виртуальные.</p>
            <div className="hero-actions">
              <button className="button primary large" onClick={() => resetCatalog()}>Выбрать товар</button>
              {!user && <button className="button ghost large" onClick={() => setModal('account')}>Узнать свой лимит</button>}
              {user && <a className="button ghost large" href="#analytics">Как считается лимит</a>}
            </div>
          </div>
          {featured && <a className="hero-split" href={'#product/' + featured.id} aria-label={`${featured.name}, ${money(featured.price)}`}>
            <ProductImage product={featured} className="hero-image" />
            <div className="hero-split-body">
              <div className="hero-split-title"><span>{featured.name}</span><strong>{money(featured.price)}</strong></div>
              <Ribbon size="lg" animate parts={previewParts(featured)} label={`${featured.name} частями`} />
            </div>
          </a>}
        </section>

        <section className={`wallet ${overview?.profile.overdue ? 'has-overdue' : ''}`} aria-label="Мои финансы">
          {overview ? <>
            <div className="wallet-cell">
              <span><Wallet size={17} />Баланс</span><strong>{money(overview.balance)}</strong>
              <button className="wallet-link" onClick={() => setModal('topup')}><Plus size={15} />Пополнить</button>
            </div>
            <div className="wallet-cell">
              <span><ShieldCheck size={17} />Лимит частями</span><strong>{money(overview.limit)}</strong>
              <a className="wallet-link" href="#analytics">Из чего он состоит</a>
            </div>
            <div className="wallet-cell">
              <span><CalendarClock size={17} />Ближайший платёж</span>
              <strong>{overview.next_payment ? money(overview.next_payment.amount) : 'Нет'}</strong>
              {overview.next_payment ? <span className={`wallet-note ${overview.next_payment.status}`}>{overview.next_payment.status === 'overdue' ? 'Просрочен с ' : ''}{day(overview.next_payment.due)}</span> : <span className="wallet-note">Платежей по графику нет</span>}
            </div>
            <div className="wallet-cell">
              <span><Layers size={17} />Долг по рассрочкам</span><strong>{money(overview.debt)}</strong>
              <a className="wallet-link" href="#installments">{overview.active} {plural(overview.active, 'активная', 'активные', 'активных')}</a>
            </div>
          </> : <div className="wallet-guest">
            <div><strong>Лимит зависит от вас</strong><p>Войдите, и Partly покажет баланс, доступный лимит и формулу, по которой он рассчитан.</p></div>
            <button className="button primary" onClick={() => setModal('account')}>Войти</button>
          </div>}
        </section>

        <section className="section">
          <div className="section-heading"><h2>Категории</h2></div>
          <div className="categories">{categories.map((name) => {
            const Icon = categoryIcons[name] ?? Grid2X2
            return <button key={name} onClick={() => resetCatalog(name)}><Icon size={22} strokeWidth={1.7} /><span>{name}</span></button>
          })}</div>
        </section>

        <section className="section">
          <div className="section-heading"><h2>Популярное</h2><button className="link" onClick={() => resetCatalog()}>Весь каталог <ChevronRight size={16} /></button></div>
          <div className="products">{products.slice(0, 10).map(productCard)}</div>
        </section>

        {overview && <div className="duo section">
          <section className="card">
            <div className="section-heading"><h2>Ближайшие платежи</h2><a className="link" href="#payments">Все платежи <ChevronRight size={16} /></a></div>
            {overview.payments.filter((p) => p.status !== 'paid').slice(0, 4).map((p) => paymentRow(p, false))}
            {!overview.payments.some((p) => p.status !== 'paid') && <p className="muted">Открытых платежей нет. Оформите покупку частями, и график появится здесь.</p>}
          </section>
          <section className="card">
            <div className="section-heading"><h2>Из чего состоит лимит</h2></div>
            <LimitChain overview={overview} />
          </section>
        </div>}
      </>}

      {page === 'catalog' && <div className="catalog">
        <aside className="rail" aria-label="Фильтры">
          <h1>Маркетплейс</h1>
          <div className="rail-list" role="group" aria-label="Категории">
            <button className={!category ? 'active' : ''} onClick={() => setCategory('')}><Grid2X2 size={18} />Все товары<small>{products.length}</small></button>
            {categories.map((name) => {
              const Icon = categoryIcons[name] ?? Grid2X2
              return <button key={name} className={category === name ? 'active' : ''} onClick={() => setCategory(name)}><Icon size={18} />{name}<small>{products.filter((p) => p.category === name).length}</small></button>
            })}
          </div>
        </aside>
        <div>
          <div className="catalog-bar">
            <p className="muted">{search ? `По запросу «${search}»: ` : ''}{visible.length} {plural(visible.length, 'товар', 'товара', 'товаров')}</p>
            <label className="sort">Сортировка<select value={sort} onChange={(event) => setSort(event.target.value)}><option value="popular">Популярные</option><option value="asc">Сначала дешевле</option><option value="desc">Сначала дороже</option></select></label>
          </div>
          {!loading && !visible.length && emptyState(Search, 'Ничего не нашлось. Попробуйте другое слово или выберите все товары.', { label: 'Показать все товары', onClick: () => { setSearch(''); setCategory('') } })}
          <div className="products">{visible.map(productCard)}</div>
        </div>
      </div>}

      {selectedProduct && <>
        <a className="link back" href="#catalog"><ArrowLeft size={17} />К каталогу</a>
        <article className="detail">
          <ProductImage product={selectedProduct} className="detail-image" />
          <div className="detail-body">
            <p className="product-category">{selectedProduct.category}</p>
            <h1>{selectedProduct.name}</h1>
            <p className="detail-spec">{selectedProduct.detail}</p>
            {selectedProduct.card && <p className="muted">Оценка {selectedProduct.card.rating.toFixed(1).replace('.', ',')} / 5 · {selectedProduct.card.review_count} {plural(selectedProduct.card.review_count, 'отзыв', 'отзыва', 'отзывов')} · Остаток по карточке {selectedProduct.card.stock} шт.</p>}
            <strong className="detail-price">{money(selectedProduct.price)}</strong>
            <div className="detail-split">
              <p><b>{selectedProduct.count} платежа по {money(selectedProduct.first)}</b> без переплаты. Первый платёж при покупке, остальные раз в неделю.</p>
              <Ribbon size="md" parts={previewParts(selectedProduct)} />
            </div>
            <div className="detail-actions">
              <button className="button primary large" onClick={() => checkout([selectedProduct])}>Купить</button>
              {cart.some((p) => p.id === selectedProduct.id)
                ? <a className="button ghost large" href="#cart">В корзину</a>
                : <button className="button ghost large" disabled={pending} onClick={() => void toggle('cart', selectedProduct)}>Добавить в корзину</button>}
              <button className={`icon favorite-inline ${selections.favorite.includes(selectedProduct.id) ? 'selected' : ''}`} aria-pressed={selections.favorite.includes(selectedProduct.id)} aria-label="В избранное" disabled={pending} onClick={() => void toggle('favorite', selectedProduct)}><Heart size={20} /></button>
            </div>
            <p className="muted fine">Перед оформлением Partly проверит лимит и объяснит решение.</p>
            {selectedProduct.card && <section>
              <h2>Характеристики</h2>
              <ul>{selectedProduct.card.specifications.map((specification) => <li key={specification}>{specification}</li>)}</ul>
            </section>}
          </div>
        </article>
      </>}

      {protectedPage && <>
        <div className="page-heading"><h1>{heading}</h1>
          {overview && page === 'payments' && <p className="muted">Осталось оплатить {money(overview.debt)}</p>}
          {overview && page === 'installments' && <p className="muted">Лимит для новых покупок {money(overview.limit)}</p>}
        </div>
        {!user && !loading && emptyState(UserRound, 'Войдите, чтобы открыть этот раздел.', { label: 'Войти', onClick: () => setModal('account') })}
        {user && page === 'favorite' && <>{!selections.favorite.length && emptyState(Heart, 'Здесь появятся товары, отмеченные сердцем.', { label: 'Открыть каталог', onClick: () => resetCatalog() })}<div className="products">{products.filter((p) => selections.favorite.includes(p.id)).map(productCard)}</div></>}
        {user && page === 'cart' && <>{cart.length ? <div className="cart">
          <div className="card cart-list">{cart.map((p) => <div className="cart-row" key={p.id}>
            <ProductImage product={p} className="thumb large" />
            <div><a href={'#product/' + p.id}><strong>{p.name}</strong></a><small className="muted">{p.category}</small></div>
            <strong>{money(p.price)}</strong>
            <button className="link" disabled={pending} onClick={() => void toggle('cart', p)}>Убрать</button>
          </div>)}</div>
          <aside className="card cart-summary">
            <span className="muted">{cart.length} {plural(cart.length, 'товар', 'товара', 'товаров')}</span>
            <strong className="cart-sum">{money(cart.reduce((sum, p) => sum + p.price, 0))}</strong>
            <Ribbon size="sm" parts={splitAmounts(cart.reduce((sum, p) => sum + p.price, 0), 4).map((amount, i) => ({ amount, status: i === 0 ? 'paid' : 'draft' }))} />
            <p className="muted">Или 4 платежа по {money(Math.ceil(cart.reduce((sum, p) => sum + p.price, 0) / 4))}</p>
            <button className="button primary block large" onClick={() => checkout(cart)}>Оформить заказ</button>
          </aside>
        </div> : emptyState(ShoppingBag, 'В корзине пока пусто.', { label: 'Открыть каталог', onClick: () => resetCatalog() })}</>}

        {overview && page === 'installments' && (() => {
          const plans = overview.orders.filter((o) => o.method === 'bnpl')
          const open = plans.filter((o) => o.paid < o.total), closed = plans.filter((o) => o.paid >= o.total)
          return plans.length ? <>
            <div className="plans">{open.map(installmentCard)}</div>
            {closed.length > 0 && <><h2 className="subheading">Погашенные</h2><div className="plans">{closed.map(installmentCard)}</div></>}
          </> : emptyState(Layers, 'Рассрочек пока нет. Выберите товар и оплатите его частями.', { label: 'Выбрать товар', onClick: () => resetCatalog() })
        })()}

        {overview && page === 'orders' && (overview.orders.length ? <div className="card">{overview.orders.map((order) => {
          const first = productById(order.items[0]?.id)
          return <div className="order-row" key={order.id}>
            {first && <ProductImage product={first} className="thumb large" />}
            <div><strong>{orderTitle(order)}</strong><small className="muted">{day(order.day)}</small></div>
            <span className={`tag ${order.method}`}>{order.method === 'bnpl' ? 'Частями' : 'Сразу'}</span>
            <strong className="order-sum">{money(order.total)}</strong>
          </div>
        })}</div> : emptyState(Package, 'Покупок пока нет.', { label: 'Открыть каталог', onClick: () => resetCatalog() }))}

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
        </div> : emptyState(CalendarClock, 'Платежей пока нет.', { label: 'Выбрать товар', onClick: () => resetCatalog() }))}

        {overview && page === 'analytics' && <div className="analytics">
          <section className="card span-2"><div className="section-heading"><h2>Из чего состоит лимит</h2></div><LimitChain overview={overview} /></section>
          <section className="card"><h2>Доходы и расходы</h2>{analyticsChart()}</section>
          <section className="card"><h2>Куда уходят деньги</h2>
            {Object.keys(overview.categories).length ? (() => {
              const entries = Object.entries(overview.categories).sort((a, b) => b[1] - a[1])
              const max = Math.max(1, ...entries.map(([, v]) => v))
              return <ul className="bars">{entries.map(([name, value]) => <li key={name}><span>{name}</span><b>{money(value)}</b><i style={{ width: `${value / max * 100}%` }} /></li>)}</ul>
            })() : <p className="muted">Расходов пока нет.</p>}
          </section>
          <section className="card span-2"><h2>История операций</h2>
            {overview.transactions.length ? <div className="ledger">{overview.transactions.map((t) => <div className="ledger-row" key={t.id}>
              <span>{ledgerLabels[t.kind] ?? t.kind}</span><small className="muted">{day(t.day)}</small>
              <strong className={t.amount > 0 ? 'plus' : ''}>{t.amount > 0 ? '+' : ''}{money(t.amount)}</strong>
            </div>)}</div> : <p className="muted">Операций пока нет.</p>}
          </section>
        </div>}

        {overview && page === 'notices' && (overview.notices.length ? <div className="card">
          {overview.notices.map((notice) => <div className={`notice ${notice.read ? '' : 'unread'}`} key={notice.id}>
            <span className="notice-icon"><Bot size={19} /></span>
            <div><p>{notice.text}</p><small className="muted">{day(notice.day)}<span className={`source ${notice.mode}`}>{mode(notice.mode)}</span></small></div>
            {!notice.read && <button className="link" disabled={pending} onClick={() => void run(async () => { await api('/notices/' + notice.id + '/read', 'POST'); await refresh() })}>Прочитано</button>}
          </div>)}
        </div> : emptyState(Bell, 'Напоминания о платежах появятся здесь.')) }

        {user && page === 'settings' && <div className="settings">
          <section className="card profile">
            <span className="avatar big">{user.name.slice(0, 1).toUpperCase()}</span>
            <div><h2>{user.name}</h2><p className="muted">{user.is_demo ? 'Демонстрационный профиль' : user.email}</p></div>
          </section>
          {(telegramEnabled || user.telegram_linked) && <section className="card">
            <h2><Send size={19} /> Напоминания в Telegram</h2>
            <p className="muted">{user.telegram_linked ? 'Бот подключён. Напоминания о платежах приходят в Telegram и остаются в Partly.' : 'Подключите бота, чтобы получать напоминания о платежах в Telegram.'}</p>
            <div className="row-actions">
              {user.telegram_linked ? <button className="button ghost" disabled={pending} onClick={() => void run(async () => {
                await api('/telegram/link', 'DELETE'); setTelegramLink(''); setUser(await api<User>('/me'))
              })}>Отключить Telegram</button> : <button className="button primary" disabled={pending} onClick={() => void run(async () => {
                setTelegramLink((await api<{ url: string }>('/telegram/link', 'POST')).url)
              })}>Подключить Telegram</button>}
              {telegramLink && !user.telegram_linked && <>
                <a className="button dark" href={telegramLink} target="_blank" rel="noreferrer">Открыть бота</a>
                <button className="link" disabled={pending} onClick={() => void run(async () => { setUser(await api<User>('/me')) })}>Проверить подключение</button>
              </>}
            </div>
          </section>}
          <section className="card row-actions">
            <a className="button dark" href="#admin">Панель управления</a>
            <button className="button ghost" disabled={pending} onClick={() => void run(async () => {
              await api('/auth/logout', 'POST'); setUser(null); setOverview(null); setSelections(emptySelections); setTelegramLink(''); go('home')
            })}><LogOut size={17} />Выйти</button>
          </section>
        </div>}
      </>}

      {page === 'admin' && user && <Admin user={user} changed={() => void refresh().catch(() => undefined)} />}
      {page === 'admin' && !user && !loading && <>
        <div className="page-heading"><h1>Панель управления</h1></div>
        {emptyState(SlidersHorizontal, 'Войдите, чтобы управлять временем и балансом.', { label: 'Войти', onClick: () => setModal('account') })}
      </>}
      {!loading && ((page.startsWith('product/') && !selectedProduct) || (!heading && !selectedProduct && !['home', 'admin'].includes(page))) &&
        emptyState(Search, 'Такой страницы нет.', { label: 'Открыть каталог', onClick: () => resetCatalog() })}
    </main>

    <footer className="footer"><div className="wrapper footer-inner">
      <span className="logo small"><Logo /></span>
      <p>Прототип сервиса оплаты частями команды «6 Колец» по кейсу Сбера. Все средства и покупки в песочнице виртуальные.</p>
      <a className="link" href="#analytics">Как считается лимит</a>
    </div></footer>

    {modal && <Modal wide={modal === 'checkout'} title={modal === 'account' ? 'Вход в Partly' : modal === 'topup' ? 'Пополнить баланс' : 'Оформление покупки'} close={() => { setModal(null); setError('') }}>
      {modal === 'account' && <AccountForm demo={demo} onUser={async (account) => { setUser(account); setModal(null); await refresh() }} />}
      {modal === 'topup' && <form className="form" onSubmit={topup}>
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
        return <div className="checkout">
          <div className="checkout-items">{basket.map((p) => <div className="cart-row" key={p.id}>
            <ProductImage product={p} className="thumb" /><div><strong>{p.name}</strong><small className="muted">{p.category}</small></div><strong>{money(p.price)}</strong>
          </div>)}
            <div className="checkout-total"><span>Итого</span><strong>{money(total)}</strong></div>
          </div>
          {!decision && <div className="choice">
            <button className="option" disabled={pending} onClick={() => void quote()}>
              <Layers size={22} /><span><b>Частями, {count} {plural(count, 'платёж', 'платежа', 'платежей')} по {money(Math.ceil(total / count))}</b><small>Partly проверит лимит и объяснит решение</small></span>
            </button>
            <button className="option" disabled={pending} onClick={() => void purchase('wallet')}>
              <Wallet size={22} /><span><b>Сразу, {money(total)}</b><small>Спишем всю сумму с баланса{overview ? `, на нём ${money(overview.balance)}` : ''}</small></span>
            </button>
            {pending && <p className="muted thinking" role="status">Андеррайтер оценивает заявку…</p>}
          </div>}
          {decision && <div className={`verdict ${decision.approved ? 'approved' : 'declined'}`} aria-live="polite">
            <div className="verdict-head">{decision.approved ? <CircleCheck size={24} /> : <CircleAlert size={24} />}<strong>{decision.approved ? 'Одобрено' : 'Не одобрено'}</strong>
              <span className={`source ${decision.mode}`}>{decision.mode === 'gigachat' ? 'Объяснение GigaChat' : 'Шаблонный режим'}</span></div>
            <p className="verdict-text">{decision.text}</p>
            <div className="meter" role="img" aria-label={`Сумма после первого платежа ${money(decision.total - (decision.amounts[0] ?? 0))} при лимите ${money(decision.limit)}`}>
              <div className="meter-track"><i className={decision.total - (decision.amounts[0] ?? 0) > decision.limit ? 'over' : ''} style={{ width: `${Math.min(100, decision.limit ? (decision.total - (decision.amounts[0] ?? 0)) / decision.limit * 100 : 100)}%` }} /></div>
              <div className="meter-legend"><span>В рассрочку {money(decision.total - (decision.amounts[0] ?? 0))}</span><span>Лимит {money(decision.limit)}</span></div>
            </div>
            {decision.limit_text && <p className="verdict-limit">{decision.limit_text}</p>}
            {decision.id && <div className="clarity" role="group" aria-label="Насколько понятно объяснение">
              <span>{rating ? 'Спасибо, оценка учтена' : 'Насколько понятно объяснение?'}</span>
              <div className="clarity-scale">{[1, 2, 3, 4, 5].map((score) => <button key={score} type="button" aria-pressed={rating === score}
                className={rating === score ? 'active' : ''} onClick={() => rate(score)}>{score}</button>)}</div>
              <small className="muted">1 — непонятно, 5 — всё ясно</small>
            </div>}
            {decision.approved && <>
              <Ribbon size="md" parts={decision.amounts.map((amount, index) => ({ amount, due: decision.dates?.[index] ?? addDays(today, index * 7), status: 'draft', caption: partCaption(index) }))} />
              <button className="button primary block large" disabled={pending} onClick={() => void purchase('bnpl')}>Оформить частями, сегодня {money(decision.amounts[0] ?? 0)}</button>
            </>}
            {!decision.approved && <div className="row-actions">
              <button className="button primary" onClick={() => setModal('topup')}>Пополнить баланс</button>
              <button className="button ghost" disabled={pending} onClick={() => void purchase('wallet')}>Оплатить сразу</button>
            </div>}
          </div>}
        </div>
      })()}
      {error && <p className="error" role="alert"><CircleAlert size={18} />{error}</p>}
    </Modal>}
  </>
}
