import { ArrowDownUp, Check, ChevronDown } from 'lucide-react'
import { useEffect, useId, useRef, useState } from 'react'

const choices = [
  ['popular', 'По умолчанию'],
  ['asc', 'Сначала дешевле'],
  ['desc', 'Сначала дороже'],
]

export function SortMenu({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  const [open, setOpen] = useState(false)
  const root = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const id = useId()
  const selected = choices.findIndex(([key]) => key === value)
  function focus(index: number) {
    root.current?.querySelectorAll<HTMLButtonElement>('.sort-choice')[index]?.focus({ preventScroll: true })
  }
  useEffect(() => {
    if (!open) return
    focus(selected)
    function outside(e: PointerEvent) {
      if (!root.current?.contains(e.target as Node)) setOpen(false)
    }
    document.addEventListener('pointerdown', outside)
    return () => document.removeEventListener('pointerdown', outside)
  }, [open, selected])

  function close() {
    setOpen(false)
    trigger.current?.focus({ preventScroll: true })
  }
  return <div className="sort" ref={root}
    onBlur={e => { if (!e.currentTarget.contains(e.relatedTarget)) setOpen(false) }}
    onKeyDown={e => {
      if (e.key === 'Escape' && open) { e.preventDefault(); close() }
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault()
        if (!open) return setOpen(true)
        const index = Number((e.target as HTMLElement).dataset.index ?? selected)
        focus((index + (e.key === 'ArrowDown' ? 1 : -1) + choices.length) % choices.length)
      }
    }}>
    <button className="sort-trigger" ref={trigger} aria-expanded={open} aria-controls={id}
      aria-label={'Сортировка: ' + choices[selected][1]} onClick={() => setOpen(!open)}>
      <ArrowDownUp size={16} />{choices[selected][1]}<ChevronDown size={16} />
    </button>
    <div className="sort-menu" id={id} role="group" aria-label="Сортировка" inert={!open}>
      {choices.map(([key, title], index) => <button key={key} className="sort-choice"
        data-index={index} aria-pressed={key === value} onClick={() => { onChange(key); close() }}>
        {title}{key === value && <Check size={17} />}
      </button>)}
    </div>
  </div>
}
