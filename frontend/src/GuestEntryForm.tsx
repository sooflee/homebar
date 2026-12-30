import { useState, type FormEvent } from 'react'
import { useNavigate } from 'react-router-dom'
import './GuestEntryForm.css'

export function entryPath(value: string): string {
  const trimmed = value.trim()
  let candidate: string
  if (/^[a-z][a-z0-9+.-]*:\/\//i.test(trimmed)) {
    try {
      candidate = new URL(trimmed).pathname
    } catch {
      return ''
    }
  } else {
    candidate = trimmed.split(/[?#]/, 1)[0]
  }
  const path = candidate.replace(/^\/+/, '')
  const tableMatch = /^t\/(.*)$/i.exec(path)
  if (tableMatch) {
    const token = tableMatch[1].replace(/\/+$/, '')
    return token ? '/t/' + encodeURIComponent(token) : ''
  }
  const barMatch = /^b\/(.*)$/i.exec(path)
  const slug = (barMatch ? barMatch[1] : path).replace(/\/+$/, '')
  return slug ? '/b/' + encodeURIComponent(slug) : ''
}

type GuestEntryFormProps = {
  initialValue?: string
  copy?: string
  label?: string
  submitLabel?: string
  placeholder?: string
  id?: string
}

export default function GuestEntryForm({
  initialValue = '',
  copy,
  label = 'Restaurant link or slug',
  submitLabel = 'Open menu',
  placeholder = 'demo-bar, /b/demo-bar, or /t/<table-token>',
  id = 'bar-slug',
}: GuestEntryFormProps) {
  const navigate = useNavigate()
  const [value, setValue] = useState(initialValue)

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const target = entryPath(value)
    if (!target) {
      return
    }
    navigate(target)
  }

  return (
    <form className="guest-entry" onSubmit={handleSubmit}>
      {copy && <p className="guest-entry-copy">{copy}</p>}
      <label htmlFor={id}>{label}</label>
      <input
        id={id}
        type="text"
        placeholder={placeholder}
        autoComplete="off"
        autoCapitalize="none"
        autoCorrect="off"
        spellCheck={false}
        required
        value={value}
        onChange={(event) => setValue(event.target.value)}
      />
      <button type="submit" disabled={!value.trim()}>
        {submitLabel}
      </button>
    </form>
  )
}
