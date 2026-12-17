import { useId } from 'react';

const BADGE_TONES = {
  emerald: 'bg-emerald-50 text-emerald-700 border-emerald-200 dark:bg-emerald-950/40 dark:text-emerald-300 dark:border-emerald-800',
  slate: 'bg-slate-100 text-slate-600 border-slate-200 dark:bg-slate-800 dark:text-slate-300 dark:border-slate-700',
  amber: 'bg-amber-50 text-amber-700 border-amber-200 dark:bg-amber-950/40 dark:text-amber-300 dark:border-amber-800',
  navy: 'bg-[#062056]/10 text-[#062056] border-[#062056]/20 dark:bg-blue-950/50 dark:text-blue-200 dark:border-blue-800',
  rose: 'bg-rose-50 text-rose-700 border-rose-200 dark:bg-rose-950/40 dark:text-rose-300 dark:border-rose-800',
};

/** Accessible pill badge for status and recommendation labels. */
export function SettingsBadge({ children, tone = 'slate', className = '' }) {
  return (
    <span
      className={`inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-semibold border leading-tight ${
        BADGE_TONES[tone] || BADGE_TONES.slate
      } ${className}`}
    >
      {children}
    </span>
  );
}

/** White card section shell with consistent header, description, divider, and generous spacing. */
export function SettingsCard({
  id,
  title,
  description,
  badge,
  headerAction,
  children,
  className = '',
  tone = 'default',
}) {
  const borderCls =
    tone === 'danger'
      ? 'border-rose-200 dark:border-rose-900/70'
      : tone === 'warning'
        ? 'border-amber-200 dark:border-amber-800/70'
        : 'border-slate-200 dark:border-slate-700';

  const headerBg =
    tone === 'danger'
      ? 'bg-rose-50/40 dark:bg-rose-950/20'
      : 'bg-white dark:bg-slate-900';

  return (
    <section
      id={id}
      className={`bg-white dark:bg-slate-900 rounded-xl border shadow-xs overflow-hidden scroll-mt-6 ${borderCls} ${className}`}
    >
      {(title || description || badge || headerAction) && (
        <div
          className={`px-6 py-4 border-b border-slate-100 dark:border-slate-800 flex flex-wrap items-start justify-between gap-3 ${headerBg}`}
        >
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-2">
              {title && (
                <h3
                  className={`text-base font-semibold tracking-tight ${
                    tone === 'danger'
                      ? 'text-rose-700 dark:text-rose-400'
                      : 'text-[#062056] dark:text-slate-100'
                  }`}
                >
                  {title}
                </h3>
              )}
              {badge}
            </div>
            {description && (
              <p className="text-xs sm:text-sm text-slate-500 dark:text-slate-400 mt-1 leading-relaxed">
                {description}
              </p>
            )}
          </div>
          {headerAction && <div className="shrink-0 flex items-center gap-2">{headerAction}</div>}
        </div>
      )}
      <div className="p-6 space-y-5">{children}</div>
    </section>
  );
}

/** Accessible toggle switch control (`role="switch"`) with smooth sliding thumb. */
export function ToggleSwitch({
  checked,
  onChange,
  disabled = false,
  id,
  ariaLabel,
  ariaLabelledBy,
  size = 'md',
}) {
  const trackSize = size === 'sm' ? 'w-9 h-5' : 'w-11 h-6';
  const thumbSize = size === 'sm' ? 'w-4 h-4' : 'w-5 h-5';
  const thumbShift =
    size === 'sm'
      ? checked
        ? 'translate-x-4'
        : 'translate-x-0.5'
      : checked
        ? 'translate-x-5'
        : 'translate-x-0.5';

  return (
    <button
      id={id}
      type="button"
      role="switch"
      aria-checked={Boolean(checked)}
      aria-label={ariaLabel}
      aria-labelledby={ariaLabelledBy}
      disabled={disabled}
      onClick={(e) => {
        e.stopPropagation();
        if (!disabled) onChange?.(!checked);
      }}
      className={`relative inline-flex shrink-0 items-center rounded-full p-0 transition-colors duration-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500 focus-visible:ring-offset-2 ${trackSize} ${
        disabled
          ? 'opacity-45 cursor-not-allowed bg-slate-200 dark:bg-slate-700'
          : checked
            ? 'bg-emerald-500 hover:bg-emerald-600 cursor-pointer'
            : 'bg-slate-200 hover:bg-slate-300 dark:bg-slate-700 dark:hover:bg-slate-600 cursor-pointer'
      }`}
    >
      <span
        aria-hidden="true"
        className={`pointer-events-none inline-block rounded-full bg-white shadow-sm ring-0 transition-transform duration-200 ${thumbSize} ${thumbShift}`}
      />
    </button>
  );
}

/** Label + concise 1-line helper description + right-aligned ToggleSwitch row. */
export function SwitchRow({
  label,
  description,
  badge,
  checked,
  onChange,
  disabled = false,
  nested = false,
  className = '',
}) {
  const labelId = useId();
  return (
    <div
      onClick={() => {
        if (!disabled) onChange?.(!checked);
      }}
      className={`flex items-start justify-between gap-4 py-3.5 transition-opacity ${
        nested ? 'ml-4 pl-4 border-l-2 border-slate-200 dark:border-slate-700' : ''
      } ${disabled ? 'opacity-55 cursor-not-allowed' : 'cursor-pointer'} ${className}`}
    >
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2">
          <span
            id={labelId}
            className="text-sm font-medium text-slate-900 dark:text-slate-100 select-none"
          >
            {label}
          </span>
          {badge}
        </div>
        {description && (
          <p className="text-xs text-slate-500 dark:text-slate-400 mt-0.5 leading-relaxed select-none">
            {description}
          </p>
        )}
      </div>
      <div className="pt-0.5 shrink-0">
        <ToggleSwitch
          checked={checked}
          onChange={onChange}
          disabled={disabled}
          ariaLabelledBy={labelId}
        />
      </div>
    </div>
  );
}

/** Bordered selectable radio card with active emerald tint, icon, bold title, and subtitle. */
export function SelectableRadioCard({
  selected,
  onSelect,
  title,
  description,
  badge,
  icon,
  disabled = false,
  className = '',
}) {
  return (
    <button
      type="button"
      role="radio"
      aria-checked={Boolean(selected)}
      disabled={disabled}
      onClick={() => {
        if (!disabled) onSelect?.();
      }}
      className={`w-full text-left rounded-xl border p-4 transition-all duration-150 flex items-start gap-3.5 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500 ${
        selected
          ? 'border-emerald-500 bg-emerald-50/70 dark:bg-emerald-950/30 ring-1 ring-emerald-500/30 shadow-xs'
          : 'border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 hover:border-slate-300 dark:hover:border-slate-600 hover:bg-slate-50/60 dark:hover:bg-slate-800/40'
      } ${disabled ? 'opacity-50 cursor-not-allowed' : 'cursor-pointer'} ${className}`}
    >
      {icon && (
        <div
          className={`shrink-0 w-9 h-9 rounded-lg flex items-center justify-center ${
            selected
              ? 'bg-emerald-500 text-white'
              : 'bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300'
          }`}
        >
          {icon}
        </div>
      )}
      <div className="min-w-0 flex-1">
        <div className="flex items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2 min-w-0">
            <span
              className={`text-sm font-semibold ${
                selected
                  ? 'text-[#062056] dark:text-emerald-200'
                  : 'text-slate-800 dark:text-slate-100'
              }`}
            >
              {title}
            </span>
            {badge}
          </div>
          <span
            aria-hidden="true"
            className={`shrink-0 w-4 h-4 rounded-full border-2 flex items-center justify-center transition-colors ${
              selected
                ? 'border-emerald-600 bg-emerald-500'
                : 'border-slate-300 dark:border-slate-600 bg-white dark:bg-slate-900'
            }`}
          >
            {selected && <span className="w-1.5 h-1.5 rounded-full bg-white" />}
          </span>
        </div>
        {description && (
          <p className="text-xs text-slate-500 dark:text-slate-400 mt-1 leading-relaxed font-normal">
            {description}
          </p>
        )}
      </div>
    </button>
  );
}

const DAY_PILLS = [
  { id: 0, label: 'Mon', full: 'Monday' },
  { id: 1, label: 'Tue', full: 'Tuesday' },
  { id: 2, label: 'Wed', full: 'Wednesday' },
  { id: 3, label: 'Thu', full: 'Thursday' },
  { id: 4, label: 'Fri', full: 'Friday' },
  { id: 5, label: 'Sat', full: 'Saturday' },
  { id: 6, label: 'Sun', full: 'Sunday' },
];

/** Rounded Day-of-Week Pill Selector (`Mon`–`Sun`) plus quick shortcuts (`Weekdays`, `Every day`). */
export function DayOfWeekSelector({ value = [], onChange }) {
  const selectedSet = new Set(value);
  const isWeekdays =
    selectedSet.size === 5 && [0, 1, 2, 3, 4].every((d) => selectedSet.has(d));
  const isEveryDay =
    selectedSet.size === 7 && [0, 1, 2, 3, 4, 5, 6].every((d) => selectedSet.has(d));

  const toggle = (dayId) => {
    const next = new Set(value);
    if (next.has(dayId)) next.delete(dayId);
    else next.add(dayId);
    onChange?.([...next].sort((a, b) => a - b));
  };

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="text-sm font-medium text-slate-700 dark:text-slate-200">
          Sending days
        </span>
        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={() => onChange?.([0, 1, 2, 3, 4])}
            className={`px-2.5 py-1 rounded-full text-xs font-medium border transition-colors ${
              isWeekdays
                ? 'bg-[#062056] text-white border-[#062056]'
                : 'bg-slate-50 dark:bg-slate-800 text-slate-600 dark:text-slate-300 border-slate-200 dark:border-slate-700 hover:bg-slate-100'
            }`}
          >
            Weekdays
          </button>
          <button
            type="button"
            onClick={() => onChange?.([0, 1, 2, 3, 4, 5, 6])}
            className={`px-2.5 py-1 rounded-full text-xs font-medium border transition-colors ${
              isEveryDay
                ? 'bg-[#062056] text-white border-[#062056]'
                : 'bg-slate-50 dark:bg-slate-800 text-slate-600 dark:text-slate-300 border-slate-200 dark:border-slate-700 hover:bg-slate-100'
            }`}
          >
            Every day
          </button>
        </div>
      </div>

      <div className="flex flex-wrap gap-2" role="group" aria-label="Sending days">
        {DAY_PILLS.map((day) => {
          const active = selectedSet.has(day.id);
          return (
            <button
              key={day.id}
              type="button"
              aria-pressed={active}
              title={day.full}
              onClick={() => toggle(day.id)}
              className={`min-w-[3.1rem] px-3.5 py-2 rounded-full text-xs font-semibold border transition-all duration-150 ${
                active
                  ? 'bg-emerald-600 text-white border-emerald-600 shadow-xs hover:bg-emerald-700'
                  : 'bg-white dark:bg-slate-900 text-slate-600 dark:text-slate-300 border-slate-200 dark:border-slate-700 hover:border-slate-300 hover:bg-slate-50 dark:hover:bg-slate-800'
              }`}
            >
              {day.label}
            </button>
          );
        })}
      </div>
    </div>
  );
}

/** Sticky floating unsaved-changes action bar with Discard + Save changes controls. */
export function StickySaveBar({
  dirty,
  saving = false,
  onSave,
  onDiscard,
  saveLabel = 'Save changes',
  message = 'You have unsaved changes',
}) {
  if (!dirty) return null;

  return (
    <div
      className="sticky bottom-16 sm:bottom-4 z-40 mt-6 mx-auto max-w-5xl transition-all duration-200 animate-fade-up"
      role="region"
      aria-live="polite"
      aria-label="Unsaved changes bar"
    >
      <div className="rounded-xl bg-[#062056] text-white px-4 sm:px-5 py-3 shadow-xl border border-white/10 flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5 min-w-0">
          <span className="h-2.5 w-2.5 rounded-full bg-[#84F500] shrink-0 animate-pulse" />
          <span className="text-xs sm:text-sm font-medium text-slate-100 truncate">
            {message}
          </span>
        </div>
        <div className="flex items-center gap-2 shrink-0">
          {onDiscard && (
            <button
              type="button"
              disabled={saving}
              onClick={onDiscard}
              className="px-3.5 py-2 rounded-lg text-xs sm:text-sm font-medium text-slate-200 hover:text-white hover:bg-white/10 border border-white/15 transition-colors disabled:opacity-50"
            >
              Discard
            </button>
          )}
          <button
            type="button"
            disabled={saving}
            onClick={onSave}
            className="inline-flex items-center gap-2 px-4 py-2 rounded-lg text-xs sm:text-sm font-semibold bg-emerald-500 hover:bg-emerald-400 text-white shadow-sm transition-colors disabled:opacity-60"
          >
            {saving && (
              <span className="inline-block w-3.5 h-3.5 border-2 border-white border-t-transparent rounded-full animate-spin" />
            )}
            <span>{saving ? 'Saving…' : saveLabel}</span>
          </button>
        </div>
      </div>
    </div>
  );
}
