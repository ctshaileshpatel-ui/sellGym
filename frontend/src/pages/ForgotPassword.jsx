import { useState } from 'react';
import { Link } from 'react-router-dom';
import BrandLogo from '../components/BrandLogo';

const INPUT_CLASS =
  'w-full border border-gray-300 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-[#062056]/25 focus:border-[#062056]';

const GENERIC_SUCCESS_MESSAGE =
  'If an account exists with this email address, you will receive a password reset link shortly. Please check your inbox.';

function parseDetailMessage(text) {
  try {
    const j = JSON.parse(text);
    const d = j.detail;
    if (typeof d === 'string') return d;
    if (Array.isArray(d)) {
      return d.map(x => (typeof x === 'string' ? x : x.msg || JSON.stringify(x))).join(' ');
    }
  } catch {
    /* ignore */
  }
  return text;
}

export default function ForgotPassword() {
  const [email, setEmail] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [submitted, setSubmitted] = useState(false);

  const handleSubmit = async (e) => {
    e.preventDefault();
    setError('');
    const cleanEmail = email.trim();
    if (!cleanEmail || !cleanEmail.includes('@') || !cleanEmail.split('@').pop().includes('.')) {
      setError('Enter a valid email address.');
      return;
    }

    setBusy(true);
    try {
      const res = await fetch('/api/auth/forgot-password', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email: cleanEmail }),
      });
      const text = await res.text();
      if (!res.ok) {
        setError(parseDetailMessage(text) || 'Unable to process your request right now.');
        return;
      }
      setSubmitted(true);
    } catch {
      setError('Could not reach the server. Check your connection and try again.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="min-h-screen flex items-center justify-center bg-gradient-to-br from-slate-50 via-white to-lime-50/50 px-4 py-10">
      <div className="max-w-md w-full space-y-6 p-8 bg-white rounded-2xl shadow-xl border border-slate-200/80">
        <div className="text-center">
          <BrandLogo variant="full" />
          <h1 className="mt-5 text-xl font-bold text-[#062056]">Forgot your password?</h1>
          <p className="mt-1.5 text-sm text-slate-600">
            Enter the email address for your sellGym workspace and we&apos;ll send a secure reset link.
          </p>
        </div>

        {submitted ? (
          <div className="space-y-4">
            <div
              role="status"
              className="rounded-xl border border-emerald-200 bg-emerald-50/80 p-4 text-sm text-emerald-900 space-y-2"
            >
              <p className="font-semibold">Check your email</p>
              <p>{GENERIC_SUCCESS_MESSAGE}</p>
              <p className="text-xs text-emerald-800/80">
                The link expires in 20 minutes and works only once. Check your spam folder if you don&apos;t see it.
              </p>
            </div>
            <div className="flex flex-col gap-2 pt-1">
              <Link
                to="/login"
                className="w-full py-2.5 px-4 rounded-lg text-sm font-semibold text-white bg-[#062056] hover:bg-[#0B2F70] transition-colors text-center shadow-sm"
              >
                Back to Login
              </Link>
              <button
                type="button"
                onClick={() => {
                  setSubmitted(false);
                  setError('');
                }}
                className="text-xs font-medium text-slate-500 hover:text-[#062056] py-1.5"
              >
                Try a different email address
              </button>
            </div>
          </div>
        ) : (
          <form className="space-y-4" onSubmit={handleSubmit} noValidate>
            <div className="space-y-1 text-left">
              <label htmlFor="forgot-email" className="block text-sm font-medium text-gray-700">
                Email address
              </label>
              <input
                id="forgot-email"
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="you@company.com"
                className={INPUT_CLASS}
                autoComplete="email"
                autoFocus
                disabled={busy}
              />
            </div>

            {error && (
              <p className="text-sm text-red-600" role="alert">
                {error}
              </p>
            )}

            <button
              type="submit"
              disabled={busy}
              className="w-full py-2.5 px-4 rounded-lg text-sm font-semibold text-white bg-[#062056] hover:bg-[#0B2F70] transition-colors disabled:opacity-50 shadow-sm"
            >
              {busy ? 'Sending reset link…' : 'Send Reset Link'}
            </button>

            <div className="text-center pt-1">
              <Link
                to="/login"
                className="text-sm font-medium text-slate-600 hover:text-[#062056] transition-colors"
              >
                Back to Login
              </Link>
            </div>
          </form>
        )}
      </div>
    </div>
  );
}
