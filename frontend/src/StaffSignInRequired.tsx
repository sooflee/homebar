import { Link } from 'react-router-dom'
import './StaffSignInRequired.css'

export default function StaffSignInRequired() {
  return (
    <div className="staff-sign-in-required">
      <h1>Staff sign in required</h1>
      <p role="alert">Sign in as staff or admin to continue.</p>
      <nav className="staff-sign-in-links" aria-label="Staff sign-in links">
        <Link to="/staff">Staff sign in</Link>
        <Link to="/login">Host log in</Link>
      </nav>
    </div>
  )
}
