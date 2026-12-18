import { useMemo, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import BrandLogo from '../components/BrandLogo';

const INPUT_CLASS =
  'w-full border border-gray-300 rounded-lg pl-3 pr-16 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-[#062056]/25 focus:border-[#062056]';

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

export default function ResetPassword() {
  const [searchParams] = useSearchParams();
  const token = (searchParams.get('token') || '').trim();

  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [showNew, setShowNew] = useState(false);
  const [showConfirm, setShowConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [success, setSuccess] = useState(false);

  const checks = useMemo(() => {
    const hasLength = newPassword.length >= 8;
    const hasUpper = /[A-Z]/.test(newPassword);
    const hasLower = /[a-z]/.test(newPassword);
    const hasDigit = /\d/.test(newPassword);
    const matches = Boolean(newPassword) && newPassword === confirmPassword;
    return {
      hasLength,
      hasUpper,
      hasLower,
      hasDigit,
      matches,
      allValid: hasLength && hasUpper && hasLower && hasDigit && matches,
    };
  }, [newPassword, confirmPassword]);

  const tokenMissing = !token || token.length < 16;

  const handleSubmit = async (e) => {
    e.preventDefault();
    setError('');
    if (tokenMissing) {
      setError('Invalid or missing password reset link. Request a new one below.');
      return;
    }
    if (!checks.hasLength || !checks.hasUpper || !checks.hasLower || !checks.hasDigit) {
      setError('Password must be at least 8 characters with uppercase, lowercase, and a number.');
      return;
    }
    if (!checks.matches) {
      setError('Passwords do not match.');
      return;
    }

    setBusy(true);
    try {
      const res = await fetch('/api/auth/reset-password', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          token,
          new_password: newPassword,
          confirm_password: confirmPassword,
        }),
      });
      const text = await res.text();
      if (!res.ok) {
        setError(parseDetailMessage(text) || 'Unable to reset password.');
        return;
      }
      setSuccess(true);
    } catch {
      setError('Could not reach the server. Check your connection and try again.');
    } finally {
      setBusy(false);
    }
  };

  const renderRequirement = (ok, label) => (
    <li className={`flex items-center gap-2 text-xs ${ok ? 'text-emerald-700 font-medium' : 'text-slate-500'}`}>
      <span
        className={`inline-flex h-4 w-4 items-center justify-center rounded-full text-[10px] font-bold ${
          ok ? 'bg-emerald-100 text-emerald-700' : 'bg-slate-100 text-slate-400'
        }`}
        aria-hidden="true"
      >
        {ok ? '✓' : '•'}
      </span>
      <span>{label}</span>
    </li>
  );

  return (
    <div className="min-h-screen flex items-center justify-center bg-gradient-to-br from-slate-50 via-white to-lime-50/50 px-4 py-10">
      <div className="max-w-md w-full space-y-6 p-8 bg-white rounded-2xl shadow-xl border border-slate-200/80">
        <div className="text-center">
          <BrandLogo variant="full" />
          <h1 className="mt-5 text-xl font-bold text-[#062056]">Set a new password</h1>
          <p className="mt-1.5 text-sm text-slate-600">
            Choose a strong password to secure your sellGym account.
          </p>
        </div>

        {success ? (
          <div className="space-y-4">
            <div
              role="status"
              className="rounded-xl border border-emerald-200 bg-emerald-50/80 p-4 text-sm text-emerald-900 space-y-1.5"
            >
              <p className="font-semibold">Password updated</p>
              <p>
                Your password has been reset successfully and all previous sessions have been signed out.
              </p>
            </div>
            <Link
              to="/login"
              className="block w-full py-2.5 px-4 rounded-lg text-sm font-semibold text-[#062056] bg-[#84F500] hover:bg-[#75da00] transition-colors text-center shadow-sm"
            >
              Sign in with your new password
            </Link>
          </div>
        ) : tokenMissing ? (
          <div className="space-y-4">
            <div
              role="alert"
              className="rounded-xl border border-red-200 bg-red-50/80 p-4 text-sm text-red-800 space-y-1"
            >
              <p className="font-semibold">Invalid reset link</p>
              <p>This password reset link is missing or malformed. Please request a fresh link.</p>
            </div>
            <Link
              to="/forgot-password"
              className="block w-full py-2.5 px-4 rounded-lg text-sm font-semibold text-white bg-[#062056] hover:bg-[#0B2F70] transition-colors text-center shadow-sm"
            >
              Request New Reset Link
            </Link>
            <div className="text-center">
              <Link to="/login" className="text-sm font-medium text-slate-600 hover:text-[#062056]">
                Back to Login
              </Link>
            </div>
          </div>
        ) : (
          <form className="space-y-4" onSubmit={handleSubmit} noValidate>
            <div className="space-y-1 text-left">
              <label htmlFor="reset-new-password" className="block text-sm font-medium text-gray-700">
                New Password
              </label>
              <div className="relative">
                <input
                  id="reset-new-password"
                  type={showNew ? 'text' : 'password'}
                  value={newPassword}
                  onChange={(e) => setNewPassword(e.target.value)}
                  className={INPUT_CLASS}
                  autoComplete="new-password"
                  autoFocus
                  disabled={busy}
                />
                <button
                  type="button"
                  onClick={() => setShowNew((v) => !v)}
                  aria-label={showNew ? 'Hide new password' : 'Show new password'}
                  className="absolute inset-y-0 right-2.5 flex items-center text-xs font-medium text-slate-500 hover:text-[#062056]"
                >
                  {showNew ? 'Hide' : 'Show'}
                </button>
              </div>
            </div>

            <div className="space-y-1 text-left">
              <label htmlFor="reset-confirm-password" className="block text-sm font-medium text-gray-700">
                Confirm Password
              </label>
              <div className="relative">
                <input
                  id="reset-confirm-password"
                  type={showConfirm ? 'text' : 'password'}
                  value={confirmPassword}
                  onChange={(e) => setConfirmPassword(e.target.value)}
                  className={INPUT_CLASS}
                  autoComplete="new-password"
                  disabled={busy}
                />
                <button
                  type="button"
                  onClick={() => setShowConfirm((v) => !v)}
                  aria-label={showConfirm ? 'Hide confirm password' : 'Show confirm password'}
                  className="absolute inset-y-0 right-2.5 flex items-center text-xs font-medium text-slate-500 hover:text-[#062056]"
                >
                  {showConfirm ? 'Hide' : 'Show'}
                </button>
              </div>
            </div>

            <ul className="rounded-xl bg-slate-50 border border-slate-200/80 p-3 space-y-1.5">
              {renderRequirement(checks.hasLength, 'At least 8 characters')}
              {renderRequirement(checks.hasUpper, 'At least one uppercase letter (A-Z)')}
              {renderRequirement(checks.hasLower, 'At least one lowercase letter (a-z)')}
              {renderRequirement(checks.hasDigit, 'At least one number (0-9)')}
              {renderRequirement(checks.matches, 'Passwords match')}
            </ul>

            {error && (
              <div role="alert" className="rounded-lg bg-red-50 border border-red-200 px-3 py-2 text-sm text-red-700 space-y-1">
                <p>{error}</p>
                <p className="text-xs">
                  Need a fresh link?{' '}
                  <Link to="/forgot-password" className="font-semibold underline hover:text-red-900">
                    Request another reset email
                  </Link>
                </p>
              </div>
            )}

            <button
              type="submit"
              disabled={busy}
              className="w-full py-2.5 px-4 rounded-lg text-sm font-semibold text-white bg-[#062056] hover:bg-[#0B2F70] transition-colors disabled:opacity-50 shadow-sm"
            >
              {busy ? 'Resetting password…' : 'Reset Password'}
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
