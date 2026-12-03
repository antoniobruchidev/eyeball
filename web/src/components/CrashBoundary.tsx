import { Component } from 'react'
import type { ReactNode } from 'react'

interface Props {
  /** What broke, for the message: "Queue", "the dashboard". */
  what: string
  /** Label of the button that renders the children again. */
  retry?: string
  children: ReactNode
}

/** Stops a render error at the nearest window instead of letting React
 * unmount the whole page. The error text is shown as-is: the person at this
 * dashboard is the one who will report it. */
export class CrashBoundary extends Component<Props, { error: Error | null }> {
  state = { error: null as Error | null }

  static getDerivedStateFromError(error: unknown) {
    return { error: error instanceof Error ? error : new Error(String(error)) }
  }

  render() {
    const { error } = this.state
    if (!error) return this.props.children
    return (
      <div className="crash" role="alert">
        <p className="error">{this.props.what} hit an error and stopped.</p>
        <pre className="crash-detail">{error.message}</pre>
        <button onClick={() => this.setState({ error: null })}>
          {this.props.retry ?? 'Try again'}
        </button>
      </div>
    )
  }
}
