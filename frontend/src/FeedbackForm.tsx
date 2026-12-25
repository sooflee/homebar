import { useId, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { useModalDialog } from './useModalDialog'
import './FeedbackForm.css'

type FeedbackKind = 'bug' | 'idea'

export default function FeedbackForm({ endpoint }: { endpoint: string }) {
  const [open, setOpen] = useState(false)
  const [kind, setKind] = useState<FeedbackKind>('bug')
  const [message, setMessage] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [status, setStatus] = useState('')
  const [error, setError] = useState('')
  const headingId = useId()
  const kindId = useId()
  const messageId = useId()
  const triggerRef = useRef<HTMLButtonElement | null>(null)
  const dialogRef = useModalDialog(open, reset, triggerRef)

  function reset() {
    setOpen(false)
    setKind('bug')
    setMessage('')
    setSubmitting(false)
    setStatus('')
    setError('')
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const trimmed = message.trim()
    if (!trimmed || submitting) return
    setSubmitting(true)
    setStatus('')
    setError('')
    try {
      const res = await fetch(endpoint, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ kind, message: trimmed }),
      })
      if (res.status === 201) {
        setStatus('Thanks — your feedback was sent.')
        setMessage('')
      } else {
        setError('Could not send feedback. Please try again.')
      }
    } catch {
      setError('Could not send feedback. Please try again.')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        className="feedback-trigger"
        onClick={() => setOpen(true)}
      >
        Send feedback
      </button>
      {open && (
        <div className="feedback-overlay">
          <div
            ref={dialogRef}
            className="feedback-dialog"
            role="dialog"
            aria-modal="true"
            aria-labelledby={headingId}
            tabIndex={-1}
          >
            <div className="feedback-dialog-header">
              <h2 id={headingId}>Send feedback</h2>
              <button type="button" className="feedback-close" onClick={reset}>
                Close
              </button>
            </div>
            <form onSubmit={(event) => void handleSubmit(event)}>
              <div className="feedback-field">
                <label htmlFor={kindId}>Type</label>
                <select
                  id={kindId}
                  value={kind}
                  onChange={(event) => setKind(event.target.value as FeedbackKind)}
                >
                  <option value="bug">Problem</option>
                  <option value="idea">Idea</option>
                </select>
              </div>
              <div className="feedback-field">
                <label htmlFor={messageId}>Message</label>
                <textarea
                  id={messageId}
                  maxLength={500}
                  rows={4}
                  value={message}
                  onChange={(event) => setMessage(event.target.value)}
                />
              </div>
              {status && (
                <p className="feedback-status" role="status">
                  {status}
                </p>
              )}
              {error && (
                <p className="feedback-error" role="alert">
                  {error}
                </p>
              )}
              <button
                type="submit"
                className="feedback-send"
                disabled={message.trim() === '' || submitting}
              >
                Send
              </button>
            </form>
          </div>
        </div>
      )}
    </>
  )
}
