import {
  ArrowDownLeft, ArrowLeft, ArrowRight, Bell, CalendarDays, ChartNoAxesColumn, ChevronRight,
  CircleHelp, CreditCard, Grid2X2, Heart, House, Layers, Package, Plus, Search, Settings,
  ShoppingBag, SlidersHorizontal, UserRound, Wallet, X,
} from 'lucide-react'
import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react'
import { api, ApiError, day, ledgerLabels, mode, money, type Decision, type Overview, type Payment, type Product, type Selections, type User } from './api'
import { Admin } from './Admin'

const emptySelections: Selections = { cart: [], favorite: [] }
const sections = [
  ['home', 'Главная', House], ['catalog', 'Маркетплейс', Grid2X2], ['orders', 'Мои покупки', Package],
  ['installments', 'Рассрочки', Layers], ['payments', 'Платежи', CreditCard],
  ['analytics', 'Аналитика', ChartNoAxesColumn], ['settings', 'Настройки', Settings],
] as const
const currentPage = () => window.location.hash.slice(1) || 'home'
const go = (page: string) => { window.location.hash = page === 'home' ? '' : page }
const labels = { paid: 'Оплачен', overdue: 'Просрочен', upcoming: 'Предстоит' }

function ProductImage({ product }: { product: Product }) {
  const position = `${(product.image % 4) * 100 / 3}% ${Math.floor(product.image / 4) * 100 / 3}%`
  return <div className="product-image" role="img" aria-label={product.name} style={{ backgroundPosition: position }} />
}

function Modal({ title, children, close }: { title: string; children: ReactNode; close: () => void }) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => { ref.current?.showModal() }, [])
  return <dialog ref={ref} className="modal" onCancel={close}>
    <div className="panel-title"><h2>{title}</h2><button className="icon" aria-label="Закрыть" onClick={close}><X size={20} /></button></div>
    {children}
  </dialog>
}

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
    <form className="form" onSubmit={submit}>
      {signup && <label>Имя<input name="name" required maxLength={60} autoComplete="name" /></label>}
      <label>Электронная почта<input name="email" type="email" required autoComplete="username" /></label>
      <label>Пароль<input name="password" type="password" minLength={8} required autoComplete={signup ? 'new-password' : 'current-password'} /></label>
      <button className="button primary" disabled={pending}>{signup ? 'Зарегистрироваться' : 'Войти'}</button>
    </form>
    {error && <p className="error" role="alert">{error}</p>}
    <div className="actions">
      {demo && <button className="button secondary" onClick={() => void submit()} disabled={pending}>Войти в демо</button>}
      <button className="link" onClick={() => setSignup(!signup)} disabled={pending}>{signup ? 'У меня есть аккаунт' : 'Создать аккаунт'}</button>
    </div>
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

  useEffect(() => {
    const update = () => { setPage(currentPage()); window.scrollTo(0, 0) }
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
        if (active) setError('Не удалось загрузить Partly. Проверьте запуск сервера и обновите страницу.')
      } finally { if (active) setLoading(false) }
    }
    void load()
    return () => { active = false }
  }, [])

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
    requireUser(() => { setError(''); setBasket(items); setDecision(null); setModal('checkout') })
  }

  function quote() {
    return run(async () => setDecision(await api<Decision>('/quote', 'POST', { product_ids: basket.map((p) => p.id) })))
  }

  function purchase(method: 'wallet' | 'bnpl') {
    return run(async () => {
      const result = await mutate<{ approved: boolean; decision?: Decision }>('/checkout', { product_ids: basket.map((p) => p.id), method })
      if (!result.approved && result.decision) { setDecision(result.decision); return }
      setModal(null)
      setMessage('Покупка оформлена')
      go(method === 'bnpl' ? 'installments' : 'orders')
      await refresh()
    })
  }

  function pay(payment: Payment) {
    return run(async () => {
      await mutate('/payments/' + payment.id)
      setMessage('Платёж проведён')
      await refresh()
    })
  }

  function topup(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const amount = Math.round(Number(new FormData(event.currentTarget).get('amount')) * 100)
    return run(async () => {
      await mutate('/wallet/top-up', { amount })
      setModal(null)
      setMessage('Виртуальный баланс пополнен')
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
    ({ notices: 'Уведомления', favorite: 'Избранное', cart: 'Корзина' } as Record<string, string>)[page]

  function productCard(product: Product) {
    const favorite = selections.favorite.includes(product.id)
    const inCart = selections.cart.includes(product.id)
    return <article className="product" key={product.id}>
      <a className="product-visual" href={'#product/' + product.id}><ProductImage product={product} /></a>
      <button className={`icon favorite ${favorite ? 'selected' : ''}`} aria-pressed={favorite} aria-label={`В избранное — ${product.name}`} disabled={pending} onClick={() => void toggle('favorite', product)}><Heart size={18} /></button>
      <div className="product-body">
        <p className="product-category">{product.category}</p>
        <a className="product-name" href={'#product/' + product.id}>{product.name}</a>
        <strong className="price">{money(product.price)}</strong>
        <div className="product-footer"><button className="split" onClick={() => checkout([product])}>{product.count} × {money(product.first)}</button>
          <button className={`icon cart-button ${inCart ? 'selected' : ''}`} aria-label={`В корзину — ${product.name}`} aria-pressed={inCart} disabled={pending} onClick={() => void toggle('cart', product)}><ShoppingBag size={18} /></button>
        </div>
      </div>
    </article>
  }

  function paymentList(rows: Payment[], compact = false) {
    if (!rows.length) return <p className="muted">Платежей пока нет.</p>
    return <div className="entries">{rows.map((payment) => <div className="entry" key={payment.id}>
      <span className="entry-icon"><CalendarDays size={18} /></span>
      <div><strong>{overview?.orders.find((order) => order.id === payment.order_id)?.items.map((item) => item.name).join(', ')}</strong>
        <small>{day(payment.due)} · Взнос {payment.number}</small></div>
      <div className="entry-end"><strong>{money(payment.amount)}</strong><small className={payment.status}>{labels[payment.status]}</small></div>
      {!compact && payment.status !== 'paid' && <button className="button secondary" disabled={pending} onClick={() => void pay(payment)}>Оплатить</button>}
    </div>)}</div>
  }

  function analytics() {
    if (!overview?.months.length) return <p className="muted">График появится после первой операции.</p>
    const max = Math.max(1, ...overview.months.flatMap((month) => [month.income, month.expenses]))
    return <><div className="chart-legend"><span>Доходы</span><span>Расходы</span></div>
      <div className="chart">{overview.months.map((month) => <div className="chart-item" key={month.month}>
        <div className="bar-pair" role="img" aria-label={`${month.month}, доходы ${money(month.income)}, расходы ${money(month.expenses)}`}>
          <i title={money(month.income)} style={{ height: `${month.income / max * 100}%` }} />
          <i title={money(month.expenses)} style={{ height: `${month.expenses / max * 100}%` }} />
        </div><small>{new Date(month.month + '-01T12:00:00').toLocaleDateString('ru-RU', { month: 'short' })}</small>
      </div>)}</div></>
  }

  function orders(installmentsOnly: boolean) {
    const rows = overview?.orders.filter((order) => !installmentsOnly || order.method === 'bnpl') ?? []
    return rows.length ? rows.map((order) => <article className="panel order" key={order.id}>
      <div className="panel-title"><div><small className="muted">{day(order.day)} · {order.method === 'bnpl' ? 'Оплата частями' : 'Оплата кошельком'}</small><h2>{order.items.map((item) => item.name).join(', ')}</h2></div><strong>{money(order.total)}</strong></div>
      {order.method === 'bnpl' && <><progress value={order.paid} max={order.total} aria-label="Прогресс погашения" /><p className="muted">Оплачено {money(order.paid)} · Осталось {money(order.total - order.paid)}</p>
        {order.paid === order.total ? <p className="muted">Рассрочка погашена</p> : <button className="button secondary" disabled={pending} onClick={() => void run(async () => {
          await mutate('/orders/' + order.id + '/repay'); setMessage('Рассрочка погашена'); await refresh()
        })}>Погасить остаток · {money(order.total - order.paid)}</button>}
        {paymentList(overview?.payments.filter((payment) => payment.order_id === order.id) ?? [])}</>}
    </article>) : <div className="panel empty"><Package size={28} /><p>{installmentsOnly ? 'Рассрочек пока нет.' : 'Покупок пока нет.'}</p><a className="button secondary" href="#catalog">Открыть каталог</a></div>
  }

  if (page === 'admin' && user?.is_admin) return <Admin back={() => go('home')} />
  return <>
    <header className="top"><div className="wrapper top-inner">
      <a className="logo" href="#home" aria-label="Partly, главная"><span className="logo-mark"><i /><i /><i /><i /></span>Partly<span className="logo-dot">.</span></a>
      <form className="search" role="search" onSubmit={(event) => { event.preventDefault(); setCategory(''); go('catalog') }}>
        <Search size={20} /><input type="search" aria-label="Поиск товаров" placeholder="Поиск по маркетплейсу" value={search} onChange={(event) => setSearch(event.target.value)} />
        {search && <button className="icon" type="submit" aria-label="Найти"><ArrowRight size={18} /></button>}
      </form>
      <div className="top-actions">
        <a className="icon" href="#favorite" aria-label="Избранное"><Heart size={21} /></a>
        <a className="icon counted" href="#cart" aria-label="Корзина"><ShoppingBag size={21} />{cart.length > 0 && <span>{cart.length}</span>}</a>
        <a className="icon counted" href="#notices" aria-label="Уведомления"><Bell size={21} />{unread > 0 && <span>{unread}</span>}</a>
        <button className="icon account" aria-label={user ? 'Настройки профиля' : 'Войти'} onClick={() => user ? go('settings') : setModal('account')}><UserRound size={20} /></button>
      </div>
    </div></header>
    <nav className="nav" aria-label="Основная навигация"><div className="wrapper nav-inner">
      {sections.map(([key, title, Icon]) => <a key={key} href={'#' + key} aria-current={page === key ? 'page' : undefined}><Icon size={17} />{title}</a>)}
    </div></nav>

    <main className="wrapper main">
      {message && <p className="message" role="status">{message}</p>}
      {error && !modal && <p className="error" role="alert">{error}</p>}
      {loading && <p className="muted" role="status">Загружаем Partly…</p>}
      {page === 'home' && <>
        <section className="hero">
          <div className="hero-content"><span className="hero-eyebrow"><Layers size={15} /> Оплата частями</span>
            <h1>Покупки сегодня.<br />Платежи по плану.</h1>
            <p>Выбирайте нужное и распределяйте оплату на равные платежи. Баланс и график всегда под рукой.</p>
            <a className="button hero-button" href="#catalog" onClick={() => { setCategory(''); setSearch('') }}>Открыть каталог <ArrowRight size={19} /></a>
          </div>
          <div className="hero-art" aria-hidden="true"><div className="orbit" /><div className="credit back-card" /><div className="credit front-card"><Layers size={25} /><span>Partly.</span><div className="card-bars"><i /><i /><i /><i /></div></div><span className="hero-plus"><Plus size={27} /></span></div>
        </section>
        <section className="section">
          <div className="section-heading"><h2>Мои финансы</h2>{overview ? <a href="#analytics" className="link">Подробнее <ChevronRight size={17} /></a> : <button className="link" onClick={() => setModal('account')}>Войти в кабинет <ChevronRight size={17} /></button>}</div>
          <div className="metrics">
            <article className="metric"><span><Wallet size={19} /> Виртуальный баланс</span><strong>{overview ? money(overview.balance) : '—'}</strong>
              <button className="link" onClick={() => requireUser(() => setModal('topup'))}><Plus size={16} /> Пополнить</button></article>
            <article className="metric"><span><Layers size={19} /> Доступный лимит</span><strong>{overview ? money(overview.limit) : '—'}</strong><a className="link" href="#analytics">Как рассчитан</a></article>
            <article className="metric"><span><CalendarDays size={19} /> Ближайший платёж</span><strong>{overview?.next_payment ? money(overview.next_payment.amount) : '—'}</strong><small>{overview?.next_payment ? day(overview.next_payment.due) : 'По графику рассрочки'}</small></article>
            <article className="metric"><span><CreditCard size={19} /> Активные рассрочки</span><strong>{overview?.active ?? '—'}</strong><a className="link" href="#installments">Мои рассрочки</a></article>
          </div>
        </section>
        <section className="section"><div className="section-heading"><h2>Популярное в каталоге</h2><a className="link" href="#catalog" onClick={() => { setCategory(''); setSearch('') }}>Весь каталог <ChevronRight size={17} /></a></div>
          <div className="chips">{categories.map((name) => <button key={name} onClick={() => { setCategory(name); setSearch(''); go('catalog') }}>{name}</button>)}</div>
          <div className="products">{products.slice(0, 8).map(productCard)}</div>
        </section>
        {overview && <div className="split-panels section">
          <section className="panel"><div className="section-heading"><h2>Доходы и расходы</h2></div>{analytics()}</section>
          <section className="panel"><div className="section-heading"><h2>Предстоящие платежи</h2><a className="link" href="#payments">Все</a></div>{paymentList(overview.payments.filter((p) => p.status !== 'paid').slice(0, 3), true)}</section>
          <section className="panel"><div className="section-heading"><h2>Последние покупки</h2><a className="link" href="#orders">Все</a></div>
            {overview.orders.length ? overview.orders.slice(0, 3).map((order) => <div className="entry" key={order.id}><span>{order.items.map((item) => item.name).join(', ')}</span><strong className="entry-end">{money(order.total)}</strong></div>) : <p className="muted">Покупок пока нет.</p>}</section>
          <section className="panel"><div className="section-heading"><h2>Уведомления</h2><a className="link" href="#notices">Все</a></div>
            {overview.notices.length ? overview.notices.slice(0, 2).map((notice) => <p key={notice.id}>{notice.text}</p>) : <p className="muted">Новых уведомлений пока нет.</p>}</section>
        </div>}
      </>}

      {page === 'catalog' && <>
        <div className="section-heading"><h1>Маркетплейс</h1><label className="sort"><SlidersHorizontal size={17} /><select aria-label="Сортировка" value={sort} onChange={(event) => setSort(event.target.value)}><option value="popular">Популярное</option><option value="asc">Сначала дешевле</option><option value="desc">Сначала дороже</option></select></label></div>
        <div className="chips"><button className={!category ? 'active' : ''} onClick={() => setCategory('')}>Все товары</button>{categories.map((name) => <button key={name} className={category === name ? 'active' : ''} onClick={() => setCategory(name)}>{name}</button>)}</div>
        {!loading && !visible.length && <div className="panel empty">Товары не найдены.</div>}
        <div className="products">{visible.map(productCard)}</div>
      </>}

      {selectedProduct && <>
        <a className="link back" href="#catalog"><ArrowLeft size={17} /> К каталогу</a>
        <article className="panel detail"><ProductImage product={selectedProduct} /><div>
          <p className="product-category">{selectedProduct.category}</p><h1>{selectedProduct.name}</h1><p>{selectedProduct.detail}</p>
          <strong className="price">{money(selectedProduct.price)}</strong>
          <p className="muted">{selectedProduct.count} платежа · первый платёж {money(selectedProduct.first)}</p>
          <div className="actions"><button className="button primary" onClick={() => checkout([selectedProduct])}>Купить</button>
            <button className="button secondary" disabled={pending} onClick={() => void toggle('cart', selectedProduct)}>{cart.some((p) => p.id === selectedProduct.id) ? 'Убрать из корзины' : 'В корзину'}</button></div>
        </div></article>
      </>}

      {protectedPage && <><div className="section-heading"><h1>{heading}</h1></div>
        {!user && !loading && <div className="panel empty"><UserRound size={26} /><p>Войдите, чтобы открыть этот раздел.</p><button className="button primary" onClick={() => setModal('account')}>Войти</button></div>}
        {user && page === 'favorite' && <>{!selections.favorite.length && <div className="panel empty">Сохраните товары, которые вам понравились.</div>}<div className="products">{products.filter((p) => selections.favorite.includes(p.id)).map(productCard)}</div></>}
        {user && page === 'cart' && <>{cart.length ? <><div className="products">{cart.map(productCard)}</div><div className="panel cart-total"><strong>Всего {money(cart.reduce((sum, p) => sum + p.price, 0))}</strong><button className="button primary" onClick={() => checkout(cart)}>Оформить заказ</button></div></> : <div className="panel empty"><ShoppingBag size={28} /><p>Корзина пуста.</p><a className="button secondary" href="#catalog">Открыть каталог</a></div>}</>}
        {overview && page === 'orders' && orders(false)}
        {overview && page === 'installments' && orders(true)}
        {overview && page === 'payments' && <section className="panel"><div className="section-heading"><h2>График платежей</h2><strong>Остаток {money(overview.debt)}</strong></div>{paymentList(overview.payments)}</section>}
        {overview && page === 'analytics' && <>
          <div className="split-panels"><section className="panel"><h2>Доходы и расходы</h2>{analytics()}</section>
            <section className="panel"><h2>Расчёт лимита</h2><dl className="facts"><dt>Доход в месяц</dt><dd>{money(overview.profile.income)}</dd><dt>Регулярные расходы</dt><dd>{money(overview.profile.expenses)}</dd><dt>Долг по рассрочкам</dt><dd>{money(overview.debt)}</dd><dt>Доступный лимит</dt><dd>{money(overview.limit)}</dd></dl>
              <p className="muted">{overview.profile.overdue ? 'Погасите текущую просрочку, чтобы восстановить доступ к оплате частями.' : overview.profile.paid_late ? 'Лимит снижен из-за погашенной просрочки.' : 'Лимит зависит от свободного дохода и уменьшается на остаток долга.'}</p></section>
            <section className="panel"><h2>Категории расходов</h2><dl className="facts">{Object.entries(overview.categories).map(([name, value]) => <Fact key={name} name={name} value={money(value)} />)}</dl>
              {!Object.keys(overview.categories).length && <p className="muted">Расходов пока нет.</p>}</section>
            <section className="panel"><h2>История операций</h2>{overview.transactions.map((transaction) => <div className="entry" key={transaction.id}><span className="entry-icon"><ArrowDownLeft size={18} /></span><div><strong>{ledgerLabels[transaction.kind]}</strong><small>{day(transaction.day)}</small></div><strong className="entry-end">{transaction.amount > 0 ? '+' : ''}{money(transaction.amount)}</strong></div>)}
              {!overview.transactions.length && <p className="muted">Операций пока нет.</p>}</section></div>
        </>}
        {overview && page === 'notices' && <section className="panel">
          {overview.notices.length ? overview.notices.map((notice) => <div className="entry" key={notice.id}>
            <span className="entry-icon"><Bell size={18} /></span><div><strong>{notice.text}</strong><small>{day(notice.day)} · {mode(notice.mode)}</small></div>
            {!notice.read && <button className="button secondary entry-end" disabled={pending} onClick={() => void run(async () => { await api('/notices/' + notice.id + '/read', 'POST'); await refresh() })}>Отметить прочитанным</button>}
          </div>) : <p className="muted">Уведомлений пока нет.</p>}
        </section>}
        {user && page === 'settings' && <section className="panel"><h2>{user.name}</h2><p>{user.is_demo ? 'Демонстрационный профиль' : user.email}</p>
          {(telegramEnabled || user.telegram_linked) && <div className="actions">
            {user.telegram_linked ? <button className="button secondary" disabled={pending} onClick={() => void run(async () => {
              await api('/telegram/link', 'DELETE'); setTelegramLink(''); setUser(await api<User>('/me'))
            })}>Отключить Telegram</button> : <button className="button secondary" disabled={pending} onClick={() => void run(async () => {
              setTelegramLink((await api<{ url: string }>('/telegram/link', 'POST')).url)
            })}>Подключить Telegram</button>}
            {telegramLink && !user.telegram_linked && <>
              <a className="button primary" href={telegramLink} target="_blank" rel="noreferrer">Открыть бота</a>
              <button className="link" disabled={pending} onClick={() => void run(async () => { setUser(await api<User>('/me')) })}>Проверить подключение</button>
            </>}
          </div>}
          <div className="actions">{user.is_admin && <a className="button secondary" href="#admin">Панель управления</a>}
            <button className="button secondary" disabled={pending} onClick={() => void run(async () => {
              await api('/auth/logout', 'POST'); setUser(null); setOverview(null); setSelections(emptySelections); setTelegramLink(''); go('home')
            })}>Выйти</button></div></section>}
      </>}

      {page === 'admin' && !loading && <div className="panel empty"><h1>Панель управления</h1><p>Требуется аккаунт администратора.</p>{!user && <button className="button primary" onClick={() => setModal('account')}>Войти</button>}</div>}
      {!loading && ((page.startsWith('product/') && !selectedProduct) || (!heading && !selectedProduct && !['home', 'admin'].includes(page))) &&
        <div className="panel empty"><h1>Страница не найдена</h1><a className="button secondary" href="#catalog">Открыть каталог</a></div>}
    </main>

    <footer className="wrapper footer"><strong>Partly.</strong><span>Учебная среда · Все средства виртуальные</span><a className="link" href="#analytics"><CircleHelp size={17} /> О лимите</a></footer>

    {modal && <Modal title={modal === 'account' ? 'Вход в Partly' : modal === 'topup' ? 'Пополнить баланс' : 'Оформление покупки'} close={() => { setModal(null); setError('') }}>
      {modal === 'account' && <AccountForm demo={demo} onUser={async (account) => { setUser(account); setModal(null); await refresh() }} />}
      {modal === 'topup' && <form className="form" onSubmit={topup}>
        <label>Сумма в рублях<input name="amount" type="number" min="0.01" max="1000000" step="0.01" required /></label>
        <button className="button primary" disabled={pending}>Пополнить</button>
      </form>}
      {modal === 'checkout' && <>
        <dl className="facts">{basket.map((product) => <Fact key={product.id} name={product.name} value={money(product.price)} />)}<Fact name="Итого" value={money(basket.reduce((sum, p) => sum + p.price, 0))} /></dl>
        <div className="actions"><button className="button secondary" disabled={pending} onClick={() => void purchase('wallet')}>Оплатить сразу</button>
          <button className="button primary" disabled={pending} onClick={() => void quote()}>{pending ? 'Подождите…' : 'Рассчитать оплату частями'}</button></div>
        {decision && <div className="quote" aria-live="polite">
          <strong>{decision.approved ? 'Покупка одобрена' : 'Покупка отклонена'}</strong>
          <p>{decision.text}</p><small>{mode(decision.mode)} · Лимит {money(decision.limit)}</small>
          {decision.approved && <><ol className="quote-amounts">{decision.amounts.map((amount, index) => <li key={index}><small>{index === 0 ? 'Сейчас' : `Взнос ${index + 1}`}</small><strong>{money(amount)}</strong></li>)}</ol>
            <button className="button primary" disabled={pending} onClick={() => void purchase('bnpl')}>Подтвердить оплату частями</button></>}
        </div>}
      </>}
      {error && <p className="error" role="alert">{error}</p>}
    </Modal>}
  </>
}

function Fact({ name, value }: { name: string; value: string }) {
  return <><dt>{name}</dt><dd>{value}</dd></>
}
