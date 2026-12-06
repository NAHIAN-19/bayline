import { Component, type ErrorInfo, type ReactNode } from 'react';
import { Button } from './ui/button';

interface State {
  failed: boolean;
}

/** Last line of defence: a render crash shows a calm message, never a stack trace. */
export class ErrorBoundary extends Component<{ children: ReactNode }, State> {
  state: State = { failed: false };

  static getDerivedStateFromError(): State {
    return { failed: true };
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    console.error('Render error', error.name, info.componentStack);
  }

  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <div role="alert" className="mx-auto mt-24 max-w-md rounded-lg border border-red-300 bg-white p-6 text-center shadow">
        <h1 className="text-lg font-semibold text-red-800">The console hit an unexpected problem</h1>
        <p className="mt-2 text-sm text-slate-700">
          Nothing was changed on the junction. Reload the page to continue; your session is restored automatically.
        </p>
        <div className="mt-4 flex justify-center gap-2">
          <Button variant="primary" onClick={() => window.location.reload()}>
            Reload
          </Button>
          <Button onClick={() => this.setState({ failed: false })}>Try again</Button>
        </div>
      </div>
    );
  }
}
