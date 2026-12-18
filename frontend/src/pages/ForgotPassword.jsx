import { useState } from 'react';
import { Link } from 'react-router-dom';
import BrandLogo from '../components/BrandLogo';
import PasswordOtpFields, { checkPasswordRules } from '../components/PasswordOtpFields';

const INPUT_CLASS =
  'w-full border border-gray-300 rounded-lg px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-[#062056]/25 focus:border-[#062056]';

const GENERIC_OTP_SENT_MESSAGE =
  'If an account exists with this email address, a 6-digit verification OTP has been sent. Please check your inbox.';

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

export default function ForgotPassword() {
  const [step, setStep] = useState('email'); // 'email' | 'otp' | 'password' | 'done'
  const [email, setEmail] = useState('');
  const [otp, setOtp] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  const handleSendOtp = async (e) => {
    if (e) e.preventDefault();
    setError('');
    setNotice('');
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
      setNotice(GENERIC_OTP_SENT_MESSAGE);
      setStep('otp');
    } catch {
      setError('Could not reach the server. Check your connection and try again.');
    } finally {
      setBusy(false);
    }
  };

  const handleVerifyOtp = async (e) => {
    e.preventDefault();
    setError('');
    setNotice('');
    const cleanOtp = otp.replace(/\D/g, '').slice(0, 6);
    if (cleanOtp.length !== 6) {
      setError('Enter the 6-digit OTP sent to your email.');
      return;
    }

    setBusy(true);
    try {
      const res = await fetch('/api/auth/verify-reset-otp', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email: email.trim(), otp: cleanOtp }),
      });
      const text = await res.text();
      if (!res.ok) {
        setError(parseDetailMessage(text) || 'Invalid or expired OTP code.');
        return;
      }
      setOtp(cleanOtp);
      setStep('password');
    } catch {
      setError('Could not verify OTP. Check your connection and try again.');
    } finally {
      setBusy(false);
    }
  };

  const handleResetPassword = async (e) => {
    e.preventDefault();
    setError('');
    const rules = checkPasswordRules(newPassword, confirmPassword);
    if (!rules.hasLength || !rules.hasUpper || !rules.hasLower || !rules.hasDigit) {
      setError('Password must be at least 8 characters with uppercase, lowercase, and a number.');
      return;
    }
    if (!rules.matches) {
      setError('Passwords do not match.');
      return;
    }

    setBusy(true);
    try {
      const res = await fetch('/api/auth/reset-password', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          email: email.trim(),
          otp: otp.trim(),
          new_password: newPassword,
          confirm_password: confirmPassword,
        }),
      });
      const text = await res.text();
      if (!res.ok) {
        setError(parseDetailMessage(text) || 'Unable to reset password.');
        return;
      }
      setStep('done');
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
          <h1 className="mt-5 text-xl font-bold text-[#062056]">
            {step === 'done'
              ? 'Password updated'
              : step === 'password'
                ? 'Set your new password'
                : step === 'otp'
                  ? 'Enter verification OTP'
                  : 'Forgot your password?'}
          </h1>
          <p className="mt-1.5 text-sm text-slate-600">
            {step === 'email' &&
              "Enter the email address for your SellGym account and we'll send a 6-digit OTP."}
            {step === 'otp' && `Enter the 6-digit verification code sent to ${email.trim()}.`}
            {step === 'password' && 'OTP verified. Choose a new password below.'}
            {step === 'done' && 'Your SellGym password has been updated successfully.'}
          </p>
        </div>

        {step === 'done' ? (
          <div className="space-y-4">
            <div
              role="status"
              className="rounded-xl border border-emerald-200 bg-emerald-50/80 p-4 text-sm text-emerald-900 space-y-1.5"
            >
              <p className="font-semibold">Password reset complete</p>
              <p>All previous active sessions have been signed out for your security.</p>
            </div>
            <Link
              to="/login"
              className="block w-full py-2.5 px-4 rounded-lg text-sm font-semibold text-[#062056] bg-[#84F500] hover:bg-[#75da00] transition-colors text-center shadow-sm"
            >
              Sign in with your new password
            </Link>
          </div>
        ) : step === 'password' ? (
          <form className="space-y-4" onSubmit={handleResetPassword} noValidate>
            <div className="rounded-lg border border-emerald-200 bg-emerald-50/70 px-3 py-2 text-xs text-emerald-800 font-medium">
              OTP verified for {email.trim()}
            </div>

            <PasswordOtpFields
              idPrefix="forgot-reset"
              newPassword={newPassword}
              onNewPasswordChange={setNewPassword}
              confirmPassword={confirmPassword}
              onConfirmPasswordChange={setConfirmPassword}
              disabled={busy}
              autoFocus
            />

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
              {busy ? 'Updating password…' : 'Update Password'}
            </button>
          </form>
        ) : step === 'otp' ? (
          <form className="space-y-4" onSubmit={handleVerifyOtp} noValidate>
            {notice && (
              <div
                role="status"
                className="rounded-xl border border-emerald-200 bg-emerald-50/80 p-3 text-xs text-emerald-900"
              >
                {notice}
              </div>
            )}

            <div className="space-y-1 text-left">
              <label htmlFor="forgot-otp" className="block text-sm font-medium text-gray-700">
                6-digit OTP code
              </label>
              <input
                id="forgot-otp"
                type="text"
                inputMode="numeric"
                maxLength={6}
                value={otp}
                onChange={(e) => setOtp(e.target.value.replace(/\D/g, '').slice(0, 6))}
                placeholder="123456"
                className={`${INPUT_CLASS} font-mono text-center text-lg tracking-[0.4em]`}
                autoComplete="one-time-code"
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
              {busy ? 'Verifying OTP…' : 'Verify OTP'}
            </button>

            <div className="flex items-center justify-between text-xs pt-1">
              <button
                type="button"
                disabled={busy}
                onClick={() => handleSendOtp(null)}
                className="font-semibold text-[#062056] hover:underline disabled:opacity-50"
              >
                Resend OTP
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => {
                  setStep('email');
                  setOtp('');
                  setError('');
                  setNotice('');
                }}
                className="text-slate-500 hover:text-[#062056]"
              >
                Change email
              </button>
            </div>
          </form>
        ) : (
          <form className="space-y-4" onSubmit={handleSendOtp} noValidate>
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
              {busy ? 'Sending OTP…' : 'Send OTP'}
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
