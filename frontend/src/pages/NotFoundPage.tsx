import { Link } from 'react-router-dom'
import { usePageTitle } from '../usePageTitle'
import './NotFoundPage.css'

export const path = '*'

export default function NotFoundPage() {
  usePageTitle('Page not found')
  return (
    <main className="not-found">
      <h1>Page not found</h1>
      <p>
        That page does not exist. <Link to="/">Back to Opentap</Link>
      </p>
      <nav aria-label="Recovery links" className="recovery-links">
        <Link to="/">Open a menu</Link>
        <Link to="/login">Host log in</Link>
        <Link to="/staff">Staff entry</Link>
      </nav>
    </main>
  )
}
