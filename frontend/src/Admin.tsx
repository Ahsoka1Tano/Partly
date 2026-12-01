import { ArrowLeft, CalendarDays, FlaskConical, RefreshCw } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { api, ApiError, day, ledgerLabels, mode, money, type Decision, type Item, type Ledger, type Payment, type User } from './api'

type AdminData = {
  today: string; users: User[]; active: number; overdue: number
  evaluation: { correct: number; total: number }
  active_orders: { id: number; user_id: number; items: Item[]; debt: number }[]
  overdue_payments: (Payment & { user_id: number })[]
  quotes: (Decision & { id: number; user_id: number; day: string })[]
  notices: { id: number; user_id: number; day: string; text: string; mode: string }[]
  ledger: (Ledger & { user_id: number })[]
}

export function Admin({ back }: { back: () => void }) {
  const [data, setData] = useState<AdminData | null>(null)
  const [target, setTarget] = useState(0)
  const [amount, setAmount] = useState('10000')
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const [success, setSuccess] = useState('')
  const operation = useRef<{ fingerprint: string; key: string } | null>(null)
  const locked = useRef(false)

  async function load() { setData(await api<AdminData>('/admin')) }
  useEffect(() => { void load().catch(() => setError('Не удалось загрузить панель управления.')) }, [])

  async function execute(path?: string, payload?: object) {
    if (locked.current) return
    locked.current = true
    setPending(true)
    setError('')
    setSuccess('')
    try {
      if (path) {
        const fingerprint = JSON.stringify([path, payload])
        if (operation.current?.fingerprint !== fingerprint) operation.current = { fingerprint, key: crypto.randomUUID() }
        await api(path, 'POST', payload, operation.current.key)
        operation.current = null
        setSuccess('Событие обработано')
      }
      await load()
    } catch (problem) {
      if (problem instanceof ApiError && problem.status < 500) operation.current = null
      setError(problem instanceof Error ? problem.message : 'Не удалось обработать событие')
    } finally { locked.current = false; setPending(false) }
  }

  const demos = data?.users.filter((user) => user.is_demo) ?? []
  const userId = target || demos[0]?.id
  const amountInKopecks = Math.round(Number(amount) * 100)
  const validAmount = amountInKopecks > 0 && amountInKopecks <= 100_000_000
  const eventPath = `/admin/users/${userId}/event`
  const approved = data?.quotes.filter((quote) => quote.approved).length ?? 0

  return <main className="wrapper main admin">
    <button className="link back" onClick={back}><ArrowLeft size={17} /> Вернуться в Partly</button>
    <div className="section-heading"><h1>Панель управления</h1><button className="button secondary" onClick={() => void execute()} disabled={pending}><RefreshCw size={17} /> Обновить</button></div>
    {error && <p className="error" role="alert">{error}</p>}
    {success && <p className="message" role="status">{success}</p>}
    {!data && !error && <p role="status">Загружаем данные…</p>}
    {data && <>
      <div className="metrics">
        <article className="metric"><span>Виртуальная дата</span><strong>{day(data.today)}</strong></article>
        <article className="metric"><span>Активные рассрочки</span><strong>{data.active}</strong></article>
        <article className="metric"><span>Просроченные платежи</span><strong>{data.overdue}</strong></article>
        <article className="metric"><span>Одобрено / отклонено</span><strong>{approved} / {data.quotes.length - approved}</strong><small>Последние {data.quotes.length} решений</small></article>
      </div>
      <div className="split-panels section">
        <section className="panel"><div className="panel-title"><h2>Время и автоплатежи</h2><CalendarDays size={21} /></div>
          <p>Переход на неделю вперёд запускает списания в срок, обрабатывает просрочки и создаёт напоминания.</p>
          <button className="button primary" onClick={() => void execute('/admin/advance')} disabled={pending}>Следующая неделя</button>
        </section>
        <section className="panel"><div className="panel-title"><h2>Демонстрационный профиль</h2><FlaskConical size={21} /></div>
          {demos.length ? <div className="form"><label>Профиль<select value={userId} onChange={(event) => setTarget(Number(event.target.value))}>
            {demos.map((user) => <option value={user.id} key={user.id}>{user.name} №{user.id}</option>)}</select></label>
            <label>Сумма в рублях<input type="number" min="0.01" max="1000000" step="0.01" value={amount} onChange={(event) => setAmount(event.target.value)} /></label>
            <div className="actions"><button className="button secondary" disabled={pending || !validAmount} onClick={() => void execute(eventPath, { kind: 'income', amount: amountInKopecks })}>Начислить доход</button>
              <button className="button secondary" disabled={pending || !validAmount} onClick={() => void execute(eventPath, { kind: 'expense', amount: amountInKopecks })}>Списать расход</button>
              <button className="button secondary" disabled={pending} onClick={() => void execute(eventPath, { kind: 'drain' })}>Обнулить баланс</button>
              <button className="button secondary" disabled={pending} onClick={() => { if (window.confirm('Очистить покупки и операции этого демонстрационного профиля?')) void execute(eventPath, { kind: 'reset' }) }}>Сбросить профиль</button></div>
          </div> : <p className="muted">Создайте демонстрационный профиль в отдельном окне браузера.</p>}
        </section>
      </div>
      <div className="split-panels section">
        <section className="panel"><h2>Проверка решений</h2><p>{data.evaluation.correct} из {data.evaluation.total} совпали с ожидаемыми решениями.</p><p className="muted">Учебные заявки, стандартные настройки оценки.</p></section>
        <section className="panel"><h2>Активные рассрочки</h2>{data.active_orders.map((order) => <div className="entry" key={order.id}>
          <div><strong>{order.items.map((item) => item.name).join(', ')}</strong><small>Заказ №{order.id} · Профиль №{order.user_id}</small></div><strong className="entry-end">{money(order.debt)}</strong>
        </div>)}{!data.active_orders.length && <p className="muted">Активных рассрочек пока нет.</p>}</section>
        <section className="panel"><h2>Просроченные платежи</h2>{data.overdue_payments.map((payment) => <div className="entry" key={payment.id}>
          <div><strong>Заказ №{payment.order_id} · Взнос {payment.number}</strong><small>Профиль №{payment.user_id} · {day(payment.due)}</small></div><strong className="entry-end">{money(payment.amount)}</strong>
        </div>)}{!data.overdue_payments.length && <p className="muted">Просроченных платежей пока нет.</p>}</section>
        <section className="panel"><h2>Решения по заявкам</h2>{data.quotes.map((quote) => <div className="entry" key={quote.id}><div>
          <strong>{quote.approved ? 'Одобрено' : 'Отклонено'} · {money(quote.total)}</strong><small>Профиль №{quote.user_id} · {day(quote.day)} · {mode(quote.mode)}</small><p>{quote.text}</p>
        </div></div>)}{!data.quotes.length && <p className="muted">Заявок пока нет.</p>}</section>
        <section className="panel"><h2>Напоминания</h2>{data.notices.map((notice) => <div className="entry" key={notice.id}><div>
          <strong>{notice.text}</strong><small>Профиль №{notice.user_id} · {day(notice.day)} · {mode(notice.mode)}</small>
        </div></div>)}{!data.notices.length && <p className="muted">Напоминаний пока нет.</p>}</section>
        <section className="panel"><h2>Пользователи</h2>{data.users.map((user) => <div className="entry" key={user.id}><div><strong>{user.name} №{user.id}</strong><small>{user.is_admin ? 'Администратор' : user.is_demo ? 'Демонстрационный профиль' : user.email}</small></div></div>)}</section>
        <section className="panel"><h2>Финансовые операции</h2>{data.ledger.map((entry) => <div className="entry" key={entry.id}><div><strong>{ledgerLabels[entry.kind]}</strong><small>Профиль №{entry.user_id} · {day(entry.day)}</small></div><strong className="entry-end">{money(entry.amount)}</strong></div>)}
          {!data.ledger.length && <p className="muted">Операций пока нет.</p>}</section>
      </div>
    </>}
  </main>
}
