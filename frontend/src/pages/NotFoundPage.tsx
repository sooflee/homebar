import { Link } from 'react-router-dom'
import './NotFoundPage.css'

export const path = '*'

export default function NotFoundPage() {
  return (
    <main className="not-found">
      <h1>Page not found</h1>
      <p>
        That page does not exist. <Link to="/">Back to Homebar</Link>
      </p>
    </main>
  )
}
