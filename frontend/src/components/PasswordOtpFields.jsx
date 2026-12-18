import { useMemo, useState } from 'react';

const DEFAULT_INPUT_CLASS =
  'w-full border border-gray-300 rounded-lg pl-3 pr-16 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-[#062056]/25 focus:border-[#062056]';

export function checkPasswordRules(newPassword, confirmPassword) {
  const hasLength = (newPassword || '').length >= 8;
  const hasUpper = /[A-Z]/.test(newPassword || '');
  const hasLower = /[a-z]/.test(newPassword || '');
  const hasDigit = /\d/.test(newPassword || '');
  const matches = Boolean(newPassword) && newPassword === confirmPassword;
  return {
    hasLength,
    hasUpper,
    hasLower,
    hasDigit,
    matches,
    allValid: hasLength && hasUpper && hasLower && hasDigit && matches,
  };
}

export function PasswordStrengthChecklist({ newPassword, confirmPassword }) {
  const checks = useMemo(
    () => checkPasswordRules(newPassword, confirmPassword),
    [newPassword, confirmPassword]
  );

  const items = [
    [checks.hasLength, 'At least 8 characters'],
    [checks.hasUpper, 'At least one uppercase letter (A-Z)'],
    [checks.hasLower, 'At least one lowercase letter (a-z)'],
    [checks.hasDigit, 'At least one number (0-9)'],
    [checks.matches, 'Passwords match'],
  ];

  return (
    <ul className="rounded-xl bg-slate-50 border border-slate-200/80 p-3 space-y-1.5">
      {items.map(([ok, label]) => (
        <li
          key={label}
          className={`flex items-center gap-2 text-xs ${ok ? 'text-emerald-700 font-medium' : 'text-slate-500'}`}
        >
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
      ))}
    </ul>
  );
}

export default function PasswordOtpFields({
  idPrefix = 'pw',
  newPassword,
  onNewPasswordChange,
  confirmPassword,
  onConfirmPasswordChange,
  disabled = false,
  autoFocus = false,
  inputClassName = DEFAULT_INPUT_CLASS,
}) {
  const [showNew, setShowNew] = useState(false);
  const [showConfirm, setShowConfirm] = useState(false);

  return (
    <div className="space-y-3">
      <div className="space-y-1 text-left">
        <label htmlFor={`${idPrefix}-new-password`} className="block text-sm font-medium text-gray-700">
          New Password
        </label>
        <div className="relative">
          <input
            id={`${idPrefix}-new-password`}
            type={showNew ? 'text' : 'password'}
            value={newPassword}
            onChange={(e) => onNewPasswordChange(e.target.value)}
            className={inputClassName}
            autoComplete="new-password"
            autoFocus={autoFocus}
            disabled={disabled}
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
        <label htmlFor={`${idPrefix}-confirm-password`} className="block text-sm font-medium text-gray-700">
          Confirm Password
        </label>
        <div className="relative">
          <input
            id={`${idPrefix}-confirm-password`}
            type={showConfirm ? 'text' : 'password'}
            value={confirmPassword}
            onChange={(e) => onConfirmPasswordChange(e.target.value)}
            className={inputClassName}
            autoComplete="new-password"
            disabled={disabled}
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

      <PasswordStrengthChecklist newPassword={newPassword} confirmPassword={confirmPassword} />
    </div>
  );
}
