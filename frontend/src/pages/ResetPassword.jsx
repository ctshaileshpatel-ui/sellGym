import { useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import BrandLogo from '../components/BrandLogo';
import PasswordOtpFields, { checkPasswordRules } from '../components/PasswordOtpFields';

function parseDetailMessage(text) {
  try {
    const j = JSON.parse(text);
    const d = j.detail;
    if (typeof d === 'string') return d;
    if (Array.isArray(d)) {
      return d.map((x) => (typeof x === 'string' ? x : x.msg || JSON.stringify(x))).join(' ');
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
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [success, setSuccess] = useState(false);

  const tokenMissing = !token || token.length < 16;

  const handleSubmit = async (e) => {
    e.preventDefault();
    setError('');
    if (tokenMissing) {
      setError('Invalid or missing password reset link. Request a fresh OTP below.');
      return;
    }
    const checks = checkPasswordRules(newPassword, confirmPassword);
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

  return (
    <div className="min-h-screen flex items-center justify-center bg-gradient-to-br from-slate-50 via-white to-lime-50/50 px-4 py-10">
      <div className="max-w-md w-full space-y-6 p-8 bg-white rounded-2xl shadow-xl border border-slate-200/80">
        <div className="text-center">
          <BrandLogo variant="full" />
          <h1 className="mt-5 text-xl font-bold text-[#062056]">Set a new password</h1>
          <p className="mt-1.5 text-sm text-slate-600">
            Choose a strong password to secure your SellGym account.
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
              className="rounded-xl border border-slate-200 bg-slate-50 p-4 text-sm text-slate-700 space-y-1"
            >
              <p className="font-semibold text-[#062056]">Reset password with 6-digit email OTP</p>
              <p>Request a quick 6-digit OTP to your email address to set a new password.</p>
            </div>
            <Link
              to="/forgot-password"
              className="block w-full py-2.5 px-4 rounded-lg text-sm font-semibold text-white bg-[#062056] hover:bg-[#0B2F70] transition-colors text-center shadow-sm"
            >
              Reset Password with OTP
            </Link>
            <div className="text-center">
              <Link to="/login" className="text-sm font-medium text-slate-600 hover:text-[#062056]">
                Back to Login
              </Link>
            </div>
          </div>
        ) : (
          <form className="space-y-4" onSubmit={handleSubmit} noValidate>
            <PasswordOtpFields
              idPrefix="reset"
              newPassword={newPassword}
              onNewPasswordChange={setNewPassword}
              confirmPassword={confirmPassword}
              onConfirmPasswordChange={setConfirmPassword}
              disabled={busy}
              autoFocus
            />

            {error && (
              <div role="alert" className="rounded-lg bg-red-50 border border-red-200 px-3 py-2 text-sm text-red-700 space-y-1">
                <p>{error}</p>
                <p className="text-xs">
                  Need a verification code?{' '}
                  <Link to="/forgot-password" className="font-semibold underline hover:text-red-900">
                    Use 6-digit OTP recovery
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
