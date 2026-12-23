import { Component } from 'react'
import type { ErrorInfo, ReactNode } from 'react'
import { reportClientError } from './errorReporting'
import { formatPageTitle } from './usePageTitle'
import './ErrorBoundary.css'

type Props = {
  children: ReactNode
}

type State = {
  hasError: boolean
}

export default class ErrorBoundary extends Component<Props, State> {
  state: State = { hasError: false }

  static getDerivedStateFromError(): State {
    return { hasError: true }
  }

  componentDidCatch(error: Error, _info: ErrorInfo): void {
    document.title = formatPageTitle('Something went wrong')
    reportClientError(error)
  }

  render() {
    if (this.state.hasError) {
      return (
        <main className="error-boundary" role="alert">
          <h1>Something went wrong</h1>
          <p>
            This page hit an unexpected problem. Reload to try again, or head back to the menu.
          </p>
          <div className="error-boundary-actions">
            <button type="button" onClick={() => window.location.reload()}>
              Reload page
            </button>
            <a href="/">Back to menu</a>
          </div>
        </main>
      )
    }
    return this.props.children
  }
}
