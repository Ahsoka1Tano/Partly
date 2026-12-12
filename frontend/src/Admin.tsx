import { CircleAlert, CircleCheck, FastForward, RefreshCw, Rewind } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { api, ApiError, day, ledgerLabels, mode, money, type Decision, type Item, type Ledger, type Payment, type User } from './api'
import { AvatarMark } from './ui'

const fallbackLabels: Record<string, string> = {
  error: 'ошибка связи', numbers: 'изменены суммы', not_one_sentence: 'больше одного предложения', jargon: 'термины', length: 'длина', currency: 'убран знак ₽', meaning: 'потерян смысл',
}
const plural = (count: number) => count % 10 === 1 && count % 100 !== 11 ? 'оценка' : [2, 3, 4].includes(count % 10) && ![12, 13, 14].includes(count % 100) ? 'оценки' : 'оценок'

type AdminData = {
  today: string; rewind_unavailable: string | null; users: User[]; active: number; overdue: number
  evaluation: { correct: number; explained: number; total: number }
  ratings: { count: number; average: number | null; distribution: number[] }
  agents: { sources: Record<string, number>; fallbacks: Record<string, number> }
  active_orders: { id: number; user_id: number; items: Item[]; debt: number }[]
  overdue_payments: (Payment & { user_id: number })[]
  quotes: (Decision & { id: number; user_id: number; day: string })[]
  notices: { id: number; user_id: number; day: string; text: string; mode: string }[]
  ledger: (Ledger & { user_id: number })[]
}

export function Admin({ user, changed }: { user: User; changed: () => void }) {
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

  async function execute(path?: string, payload?: object, done = 'Событие обработано') {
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
        setSuccess(done)
        changed()
      }
      await load()
    } catch (problem) {
      if (problem instanceof ApiError && problem.status < 500) operation.current = null
      setError(problem instanceof Error ? problem.message : 'Не удалось обработать событие')
    } finally { locked.current = false; setPending(false) }
  }

  // The admin manages every demo profile; any other user manages only their own wallet.
  const demos = data?.users.filter((profile) => user.is_admin ? profile.is_demo : profile.id === user.id) ?? []
  const userId = target || demos[0]?.id
  const amountInKopecks = Math.round(Number(amount) * 100)
  const validAmount = amountInKopecks > 0 && amountInKopecks <= 100_000_000
  const eventPath = `/admin/users/${userId}/event`
  const approved = data?.quotes.filter((quote) => quote.approved).length ?? 0
  const share = data && data.evaluation.total ? Math.round(data.evaluation.correct / data.evaluation.total * 100) : 0

  const chosen = demos.find((profile) => profile.id === userId)

  return <div className="admin">
    <div className="page-heading"><h1>Панель управления</h1>
      <button className="button ghost small" onClick={() => void execute()} disabled={pending}><RefreshCw size={16} />Обновить</button>
    </div>
      {error && <p className="error" role="alert"><CircleAlert size={18} />{error}</p>}
      {success && <p className="toast" role="status"><CircleCheck size={18} />{success}</p>}
      {!data && !error && <p className="muted loading" role="status">Загружаем данные…</p>}
      {data && <>
        <section className="clock">
          <div>
            <span className="clock-label">Виртуальная дата</span>
            <strong className="clock-date">{day(data.today)}</strong>
            <p>Переход на неделю вперёд проводит автоплатежи, отмечает просрочки и отправляет напоминания. Время общее для всех пользователей Partly.</p>
            {data.rewind_unavailable && <p className="fine">{data.rewind_unavailable}</p>}
          </div>
          <div className="row-actions clock-actions">
            <button className="button ghost large" onClick={() => void execute('/admin/rewind', { today: data.today }, 'Неделя отмотана')} disabled={pending || Boolean(data.rewind_unavailable)}><Rewind size={19} />Предыдущая неделя</button>
            <button className="button primary large" onClick={() => void execute('/admin/advance', undefined, 'Неделя прошла')} disabled={pending}><FastForward size={19} />Следующая неделя</button>
          </div>
          <dl className="clock-stats">
            <div><dt>Активные рассрочки</dt><dd>{data.active}</dd></div>
            <div className={data.overdue ? 'alert' : ''}><dt>Просроченные платежи</dt><dd>{data.overdue}</dd></div>
            <div><dt>Одобрено из последних заявок</dt><dd>{approved} из {data.quotes.length}</dd></div>
          </dl>
        </section>

        <div className="duo section">
          <section className="card">
            <h2>Проверка андеррайтера</h2>
            <p className="eval-score"><strong>{data.evaluation.correct} из {data.evaluation.total}</strong><span>{share}% решений совпали с эталоном</span></p>
            <div className="eval-grid" role="img" aria-label={`${data.evaluation.correct} верных решений из ${data.evaluation.total}`}>
              {Array.from({ length: data.evaluation.total }, (_, index) => <i key={index} className={index < data.evaluation.correct ? 'ok' : 'miss'} />)}
            </div>
            <p className="muted fine">50 синтетических заявок с эталонными решениями. Цель кейса — не менее 90% совпадений.</p>
            <p className="eval-line"><strong>{data.evaluation.explained} из {data.evaluation.total}</strong> объяснений решения и лимита прошли проверку: одно предложение, точные суммы, без терминов.</p>
          </section>

          <section className="card">
            <h2>{user.is_admin ? 'Демо-профиль' : 'Мой баланс'}</h2>
            {demos.length ? <div className="form">
              <label>Профиль<select value={userId} onChange={(event) => setTarget(Number(event.target.value))}>
                {demos.map((user) => <option value={user.id} key={user.id}>{user.name}, №{user.id}</option>)}</select></label>
              <label>Сумма, ₽<input type="number" min="0.01" max="1000000" step="0.01" value={amount} onChange={(event) => setAmount(event.target.value)} /></label>
              <div className="row-actions">
                <button className="button ghost" disabled={pending || !validAmount} onClick={() => void execute(eventPath, { kind: 'income', amount: amountInKopecks }, 'Доход начислен')}>Начислить доход</button>
                <button className="button ghost" disabled={pending || !validAmount} onClick={() => void execute(eventPath, { kind: 'expense', amount: amountInKopecks }, 'Расход списан')}>Списать расход</button>
                <button className="button ghost" disabled={pending} onClick={() => void execute(eventPath, { kind: 'drain' }, 'Баланс обнулён')}>Обнулить баланс</button>
                {chosen?.is_demo && <button className="button danger-ghost" disabled={pending} onClick={() => { if (window.confirm('Очистить покупки и операции этого демо-профиля?')) void execute(eventPath, { kind: 'reset' }, 'Профиль сброшен') }}>Сбросить профиль</button>}
              </div>
            </div> : <p className="muted">Демо-профилей пока нет. Откройте Partly в другом окне браузера и войдите в демо.</p>}
          </section>
        </div>

        <div className="duo section">
          <section className="card">
            <h2>Понятность объяснений</h2>
            {data.ratings.count ? <>
              <p className="eval-score"><strong>{data.ratings.average?.toLocaleString('ru-RU')} из 5</strong><span>средняя оценка, {data.ratings.count} {plural(data.ratings.count)}</span></p>
              <div className="score-bars" role="img" aria-label={`Распределение оценок от 1 до 5: ${data.ratings.distribution.join(', ')}`}>
                {data.ratings.distribution.map((count, index) => <div key={index}><i style={{ height: `${Math.max(4, count / Math.max(...data.ratings.distribution) * 100)}%` }} /><span>{count}</span><small>{index + 1}</small></div>)}
              </div>
            </> : <p className="muted">Оценок пока нет. Пользователь ставит оценку от 1 до 5 в окне решения.</p>}
          </section>
          <section className="card">
            <h2>Работа ИИ-агентов</h2>
            <dl className="agent-stats">
              <div><dt>Ответы GigaChat</dt><dd>{data.agents.sources.gigachat ?? 0}</dd></div>
              <div><dt>Шаблонный режим</dt><dd>{data.agents.sources.template ?? 0}</dd></div>
            </dl>
            <p className="muted fine">По последним 100 решениям и 100 напоминаниям.{Object.keys(data.agents.fallbacks).length ? ' Отклонённые ответы GigaChat: ' + Object.entries(data.agents.fallbacks).map(([reason, count]) => `${fallbackLabels[reason] ?? reason} — ${count}`).join(', ') + '.' : ' Отклонённых ответов GigaChat нет.'}</p>
          </section>
        </div>

        <div className="admin-grid section">
          <section className="card span-2"><h2>Решения по заявкам</h2>
            {data.quotes.map((quote) => <div className="log-row" key={quote.id}>
              <span className={`verdict-dot ${quote.approved ? 'ok' : 'miss'}`} aria-label={quote.approved ? 'Одобрено' : 'Отклонено'} />
              <div><p>{quote.text}</p><small className="muted">Профиль №{quote.user_id}, {day(quote.day)}, сумма {money(quote.total)}, лимит {money(quote.limit)}<span className={`source ${quote.mode}`}>{mode(quote.mode)}</span></small></div>
            </div>)}
            {!data.quotes.length && <p className="muted">Заявок пока нет.</p>}
          </section>
          <section className="card"><h2>Просроченные платежи</h2>
            {data.overdue_payments.map((payment) => <div className="log-row" key={payment.id}>
              <div><strong>Заказ №{payment.order_id}, платёж {payment.number}</strong><small className="muted">Профиль №{payment.user_id}, срок {day(payment.due)}</small></div>
              <strong className="end overdue-text">{money(payment.amount)}</strong>
            </div>)}
            {!data.overdue_payments.length && <p className="muted">Просрочек нет.</p>}
          </section>
          <section className="card"><h2>Активные рассрочки</h2>
            {data.active_orders.map((order) => <div className="log-row" key={order.id}>
              <div><strong>{order.items.map((item) => item.name).join(', ')}</strong><small className="muted">Заказ №{order.id}, профиль №{order.user_id}</small></div>
              <strong className="end">{money(order.debt)}</strong>
            </div>)}
            {!data.active_orders.length && <p className="muted">Активных рассрочек нет.</p>}
          </section>
          <section className="card"><h2>Напоминания агента</h2>
            {data.notices.map((notice) => <div className="log-row" key={notice.id}><div>
              <p>{notice.text}</p><small className="muted">Профиль №{notice.user_id}, {day(notice.day)}<span className={`source ${notice.mode}`}>{mode(notice.mode)}</span></small>
            </div></div>)}
            {!data.notices.length && <p className="muted">Напоминаний пока нет.</p>}
          </section>
          <section className="card"><h2>Пользователи</h2>
            {data.users.map((profile) => <div className="log-row" key={profile.id}><span className="avatar"><AvatarMark name={profile.name} /></span>
              <div><strong>{profile.name}, №{profile.id}</strong><small className="muted">{profile.is_admin ? 'Администратор' : profile.is_demo ? 'Демо-профиль' : profile.email}</small></div></div>)}
          </section>
          <section className="card span-2"><h2>Финансовые операции</h2>
            <div className="ledger">{data.ledger.map((entry) => <div className="ledger-row" key={entry.id}>
              <span>{ledgerLabels[entry.kind] ?? entry.kind}</span><small className="muted">Профиль №{entry.user_id}, {day(entry.day)}</small>
              <strong className={entry.amount > 0 ? 'plus' : ''}>{entry.amount > 0 ? '+' : ''}{money(entry.amount)}</strong>
            </div>)}</div>
            {!data.ledger.length && <p className="muted">Операций пока нет.</p>}
          </section>
        </div>
      </>}
  </div>
}
