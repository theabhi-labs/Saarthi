import { Component, type ReactNode } from 'react';

interface StartupErrorBoundaryProps {
  children: ReactNode;
}

interface StartupErrorBoundaryState {
  hasError: boolean;
  errorMessage: string;
}

export class StartupErrorBoundary extends Component<
  StartupErrorBoundaryProps,
  StartupErrorBoundaryState
> {
  public constructor(props: StartupErrorBoundaryProps) {
    super(props);
    this.state = { hasError: false, errorMessage: '' };
  }

  public static getDerivedStateFromError(error: Error): StartupErrorBoundaryState {
    return { hasError: true, errorMessage: error.message };
  }

  public override componentDidCatch(error: Error): void {
    console.error('Saarthi renderer error boundary caught error:', error.message);
  }

  public override render(): ReactNode {
    if (this.state.hasError) {
      return (
        <div className="flex h-full flex-col items-center justify-center bg-[var(--bg-canvas)] p-8 text-center">
          <h1 className="text-xl font-semibold text-[var(--text-primary)]">
            Saarthi encountered an interface error
          </h1>
          <p className="mt-2 max-w-md text-sm text-[var(--text-secondary)]">
            {this.state.errorMessage || 'An unexpected UI error occurred.'}
          </p>
          <button
            type="button"
            onClick={() => {
              this.setState({ hasError: false, errorMessage: '' });
            }}
            className="mt-5 rounded-lg bg-[var(--accent-blue)] px-4 py-2 text-sm font-medium text-white hover:opacity-90"
          >
            Recover Interface
          </button>
        </div>
      );
    }
    return this.props.children;
  }
}
