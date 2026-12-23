import { Component } from 'react';

function isChunkLoadError(error) {
  const msg = String(error?.message || error || '').toLowerCase();
  return (
    msg.includes('failed to fetch dynamically imported module') ||
    msg.includes('loading chunk') ||
    msg.includes('loading css chunk') ||
    msg.includes('importing a module script failed') ||
    msg.includes('error loading dynamically imported module')
  );
}

export default class ErrorBoundary extends Component {
  constructor(props) {
    super(props);
    this.state = { hasError: false, error: null };
  }

  static getDerivedStateFromError(error) {
    return { hasError: true, error };
  }

  componentDidCatch(error, info) {
    console.error('[ErrorBoundary]', this.props.scope || 'ui', error, info);
  }

  componentDidUpdate(prevProps) {
    if (this.state.hasError && this.props.resetKey !== prevProps.resetKey) {
      this.setState({ hasError: false, error: null });
    }
  }

  handleRetry = () => {
    this.setState({ hasError: false, error: null });
  };

  handleReload = () => {
    window.location.reload();
  };

  render() {
    if (!this.state.hasError) {
      return this.props.children;
    }

    const chunkErr = isChunkLoadError(this.state.error);
    return (
      <div className="min-h-[60vh] flex items-center justify-center p-6">
        <div className="max-w-md w-full rounded-2xl border border-slate-200 dark:border-gray-700 bg-white dark:bg-gray-900 p-6 shadow-sm text-center space-y-4">
          <div className="mx-auto h-11 w-11 rounded-xl bg-amber-50 dark:bg-amber-900/30 text-amber-600 flex items-center justify-center text-xl font-bold">
            !
          </div>
          <div className="space-y-1.5">
            <h2 className="text-base font-bold text-[#062056] dark:text-slate-100">
              {chunkErr ? 'A new version of sellGym is available' : 'Something went wrong loading this view'}
            </h2>
            <p className="text-xs text-slate-500 dark:text-gray-400 leading-relaxed">
              {chunkErr
                ? 'A page module was updated on the server. Reload once to fetch the latest bundle.'
                : 'Your campaign data is safe. You can retry this section or return to the dashboard.'}
            </p>
          </div>
          <div className="flex items-center justify-center gap-2.5 pt-1">
            {chunkErr ? (
              <button
                type="button"
                onClick={this.handleReload}
                className="px-4 py-2 rounded-lg bg-[#062056] text-white text-xs font-semibold hover:bg-[#0B2F70] transition-colors"
              >
                Reload Page
              </button>
            ) : (
              <>
                <button
                  type="button"
                  onClick={this.handleRetry}
                  className="px-4 py-2 rounded-lg bg-[#062056] text-white text-xs font-semibold hover:bg-[#0B2F70] transition-colors"
                >
                  Try Again
                </button>
                <a
                  href="/dashboard"
                  className="px-4 py-2 rounded-lg border border-slate-200 dark:border-gray-700 text-xs font-semibold text-slate-700 dark:text-slate-200 hover:bg-slate-50 dark:hover:bg-gray-800 no-underline"
                >
                  Dashboard
                </a>
              </>
            )}
          </div>
        </div>
      </div>
    );
  }
}
