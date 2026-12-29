import { useCallback, useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  RiSunLine,
  RiCheckboxCircleLine,
  RiCalendarCheckLine,
  RiTimerFlashLine,
  RiPaletteLine,
  RiShieldCheckLine,
  RiWhatsappLine,
  RiAlertLine,
  RiArrowRightLine,
  RiSettings3Line,
  RiCloseLine,
  RiCheckLine,
  RiSparkling2Line,
  RiBriefcaseLine,
} from 'react-icons/ri';
import { api } from '../api';

const FILTERS = [
  { key: 'all', label: 'All Actions' },
  { key: 'checklist', label: 'Checklists' },
  { key: 'follow_up', label: 'Follow-Ups' },
  { key: 'renewal', label: 'Renewals' },
  { key: 'celebration', label: 'Birthdays & Anniversaries' },
];

function kindBadge(item) {
  if (item.overdue) {
    return { text: 'Overdue', cls: 'bg-rose-100 text-rose-800 dark:bg-rose-900/40 dark:text-rose-300' };
  }
  if (item.days_away === 0) {
    return { text: 'Today', cls: 'bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-300' };
  }
  if (item.kind === 'celebration') {
    return { text: 'Celebration', cls: 'bg-indigo-100 text-indigo-800 dark:bg-indigo-900/40 dark:text-indigo-300' };
  }
  if (item.kind === 'checklist') {
    return { text: 'Checklist', cls: 'bg-blue-100 text-blue-800 dark:bg-blue-900/40 dark:text-blue-300' };
  }
  return { text: 'Upcoming', cls: 'bg-emerald-100 text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-300' };
}

export default function TodayHub() {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [filter, setFilter] = useState('all');
  const [showRolePicker, setShowRolePicker] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  const load = useCallback(async () => {
    try {
      const res = await api.get('/crm/today');
      setData(res);
      setError('');
    } catch (err) {
      setError(err?.message || "Could not load today's follow-ups");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const handleSelectIndustry = async (key) => {
    setBusy(true);
    setError('');
    try {
      const res = await api.put('/crm/workspace', { industry: key });
      setShowRolePicker(false);
      setNotice(`Workspace adapted for ${res.preset.name}. You can switch anytime.`);
      await load();
    } catch (err) {
      setError(err?.message || 'Could not update workspace industry');
    } finally {
      setBusy(false);
    }
  };

  const items = useMemo(() => {
    const all = data?.action_items || [];
    if (filter === 'all') return all;
    return all.filter((it) => it.kind === filter);
  }, [data, filter]);

  const preset = data?.workspace?.preset;
  const labels = preset?.labels || {};
  const summary = data?.summary || {};
  const shouldShowPicker = showRolePicker || (data && !data.workspace?.industry_chosen);

  return (
    <div className="min-h-0 flex-1 overflow-y-auto overflow-x-hidden w-full bg-slate-50 dark:bg-slate-950">
      <div className="max-w-7xl mx-auto p-4 sm:p-6 lg:p-8 pb-24 sm:pb-12 space-y-6">
        {/* Header */}
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
          <div>
            <div className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-semibold bg-emerald-100 text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-300 mb-2">
              <RiSunLine size={14} />
              {preset ? preset.short_name : 'Workspace'} · {data?.today || 'Today'}
            </div>
            <h1 className="text-2xl sm:text-3xl font-bold text-slate-900 dark:text-white tracking-tight">
              Today&apos;s Follow-Ups
            </h1>
            <p className="text-sm text-slate-600 dark:text-slate-400 mt-1">
              {preset?.description || 'One place for overdue checklists, client follow-ups, renewals, and celebrations.'}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2 shrink-0">
            <button
              type="button"
              onClick={() => setShowRolePicker((v) => !v)}
              className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 text-sm font-medium text-slate-700 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800"
            >
              <RiSettings3Line size={16} />
              Switch Industry
            </button>
            <Link
              to="/checklists"
              className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-emerald-600 text-white text-sm font-semibold hover:bg-emerald-700 shadow-sm !no-underline"
            >
              <RiCheckboxCircleLine size={16} />
              {labels.new_checklist || 'Open Checklists'}
            </Link>
          </div>
        </div>

        {/* Alerts */}
        {error && (
          <div className="flex items-start gap-2.5 p-3.5 rounded-xl bg-rose-50 border border-rose-200 text-rose-800 dark:bg-rose-950/50 dark:border-rose-800 dark:text-rose-200 text-sm">
            <RiAlertLine className="shrink-0 mt-0.5" size={18} />
            <div className="flex-1">{error}</div>
            <button type="button" onClick={() => setError('')}><RiCloseLine size={18} /></button>
          </div>
        )}
        {notice && (
          <div className="flex items-start gap-2.5 p-3.5 rounded-xl bg-emerald-50 border border-emerald-200 text-emerald-800 dark:bg-emerald-950/50 dark:border-emerald-800 dark:text-emerald-200 text-sm">
            <RiCheckLine className="shrink-0 mt-0.5" size={18} />
            <div className="flex-1">{notice}</div>
            <button type="button" onClick={() => setNotice('')}><RiCloseLine size={18} /></button>
          </div>
        )}

        {/* Onboarding Industry Role Selector */}
        {shouldShowPicker && (
          <div className="rounded-2xl border border-emerald-200 dark:border-emerald-800/70 bg-gradient-to-br from-emerald-50 to-white dark:from-emerald-950/30 dark:to-slate-900 p-5 space-y-4">
            <div className="flex items-start justify-between gap-3">
              <div>
                <div className="inline-flex items-center gap-1.5 text-xs font-bold uppercase tracking-wider text-emerald-700 dark:text-emerald-400">
                  <RiSparkling2Line size={14} />
                  {data?.workspace?.industry_chosen ? 'Switch Your Industry Preset' : 'Step 1: Choose Your Business Type'}
                </div>
                <h2 className="text-lg font-bold text-slate-900 dark:text-white mt-0.5">
                  Personalize labels, starter checklists &amp; templates in one click
                </h2>
                <p className="text-xs text-slate-600 dark:text-slate-400 mt-0.5">
                  Same reliable core platform underneath — your existing clients, campaigns, and history never change.
                </p>
              </div>
              {data?.workspace?.industry_chosen && (
                <button
                  type="button"
                  onClick={() => setShowRolePicker(false)}
                  className="text-slate-400 hover:text-slate-600"
                >
                  <RiCloseLine size={20} />
                </button>
              )}
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
              {(data?.workspace?.available_industries || []).map((ind) => {
                const active = data?.workspace?.industry === ind.key && data?.workspace?.industry_chosen;
                return (
                  <button
                    key={ind.key}
                    type="button"
                    disabled={busy}
                    onClick={() => handleSelectIndustry(ind.key)}
                    className={`text-left rounded-xl p-4 border transition bg-white dark:bg-slate-900 ${
                      active
                        ? 'border-emerald-500 ring-2 ring-emerald-500/20'
                        : 'border-slate-200 dark:border-slate-800 hover:border-emerald-400'
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2 mb-1.5">
                      <RiBriefcaseLine className="text-emerald-600 dark:text-emerald-400" size={18} />
                      {active && (
                        <span className="text-[10px] font-bold uppercase px-2 py-0.5 rounded-full bg-emerald-100 text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-300">
                          Selected
                        </span>
                      )}
                    </div>
                    <div className="text-sm font-bold text-slate-900 dark:text-white">{ind.name}</div>
                    <div className="text-xs text-slate-500 dark:text-slate-400 mt-1 line-clamp-3">
                      {ind.description}
                    </div>
                  </button>
                );
              })}
            </div>
          </div>
        )}

        {/* Approval Warning Banner */}
        {summary.automations_waiting_approval > 0 && (
          <div className="rounded-xl border border-amber-200 bg-amber-50 dark:border-amber-800 dark:bg-amber-950/40 px-4 py-3 flex flex-col sm:flex-row sm:items-center justify-between gap-2 text-sm text-amber-900 dark:text-amber-200">
            <div className="flex items-center gap-2">
              <RiAlertLine className="shrink-0" size={18} />
              <span>
                <strong>{summary.automations_waiting_approval}</strong> active date automation
                {summary.automations_waiting_approval === 1 ? ' is' : 's are'} waiting on campaign approval before enrolling clients.
              </span>
            </div>
            <Link to="/automations" className="font-semibold underline shrink-0">
              Review Automations →
            </Link>
          </div>
        )}

        {/* KPI Cards */}
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 sm:gap-4">
          <Link
            to="/checklists"
            className="rounded-2xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 p-4 hover:border-emerald-400 transition !no-underline"
          >
            <div className="text-xs font-medium text-slate-500 dark:text-slate-400">
              {labels.missing_items || 'Pending Checklist Items'}
            </div>
            <div className="text-2xl font-bold text-rose-600 dark:text-rose-400 mt-1">
              {summary.pending_items_total ?? 0}
            </div>
            <div className="text-[11px] text-slate-500 mt-1">
              {summary.overdue_checklists ?? 0} overdue · {summary.due_today_checklists ?? 0} due today
            </div>
          </Link>

          <Link
            to="/clients"
            className="rounded-2xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 p-4 hover:border-emerald-400 transition !no-underline"
          >
            <div className="text-xs font-medium text-slate-500 dark:text-slate-400">Follow-Ups Due</div>
            <div className="text-2xl font-bold text-amber-600 dark:text-amber-400 mt-1">
              {summary.due_followups ?? 0}
            </div>
            <div className="text-[11px] text-slate-500 mt-1">
              Across {summary.total_clients ?? 0} CRM contacts
            </div>
          </Link>

          <Link
            to="/clients"
            className="rounded-2xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 p-4 hover:border-emerald-400 transition !no-underline"
          >
            <div className="text-xs font-medium text-slate-500 dark:text-slate-400">Renewals (Next 7d)</div>
            <div className="text-2xl font-bold text-indigo-600 dark:text-indigo-400 mt-1">
              {summary.upcoming_renewals_7d ?? 0}
            </div>
            <div className="text-[11px] text-slate-500 mt-1">Includes overdue renewals</div>
          </Link>

          <Link
            to="/automations"
            className="rounded-2xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 p-4 hover:border-emerald-400 transition !no-underline"
          >
            <div className="text-xs font-medium text-slate-500 dark:text-slate-400">Active Automations</div>
            <div className="text-2xl font-bold text-emerald-600 dark:text-emerald-400 mt-1">
              {summary.active_automations ?? 0}
            </div>
            <div className="text-[11px] text-slate-500 mt-1">
              {summary.celebrations_today ?? 0} celebration(s) today
            </div>
          </Link>
        </div>

        {/* Main Split: Action Queue + Right Quick Rail */}
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
          {/* Action Queue */}
          <div className="lg:col-span-8 rounded-2xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 overflow-hidden">
            <div className="p-4 border-b border-slate-100 dark:border-slate-800 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
              <h2 className="text-base font-bold text-slate-900 dark:text-white">
                Action Queue ({items.length})
              </h2>
              <div className="flex flex-wrap gap-1.5">
                {FILTERS.map((f) => (
                  <button
                    key={f.key}
                    type="button"
                    onClick={() => setFilter(f.key)}
                    className={`px-2.5 py-1 rounded-full text-xs font-semibold border transition ${
                      filter === f.key
                        ? 'bg-[#062056] text-white border-[#062056] dark:bg-emerald-500 dark:text-slate-950 dark:border-emerald-500'
                        : 'bg-white dark:bg-slate-950 text-slate-600 dark:text-slate-300 border-slate-200 dark:border-slate-700'
                    }`}
                  >
                    {f.label}
                  </button>
                ))}
              </div>
            </div>

            {loading ? (
              <div className="p-8 text-center text-sm text-slate-500">Loading today&apos;s queue…</div>
            ) : items.length === 0 ? (
              <div className="p-8 text-center space-y-2">
                <RiCheckboxCircleLine className="mx-auto text-emerald-500" size={32} />
                <div className="text-sm font-semibold text-slate-800 dark:text-slate-200">
                  {summary.total_clients === 0
                    ? 'No clients added yet'
                    : "You're all caught up for the next 7 days"}
                </div>
                <p className="text-xs text-slate-500 dark:text-slate-400 max-w-md mx-auto">
                  {summary.total_clients === 0
                    ? 'Import a CSV in Leads, add key dates (renewal, follow-up, birthday) in Clients & Dates, or create your first checklist.'
                    : 'No overdue checklists, follow-ups, or renewals are waiting in this filter.'}
                </p>
              </div>
            ) : (
              <div className="divide-y divide-slate-100 dark:divide-slate-800">
                {items.map((item) => {
                  const badge = kindBadge(item);
                  return (
                    <div key={item.id} className="p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3 hover:bg-slate-50 dark:hover:bg-slate-800/40 transition">
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-2 mb-1">
                          <span className={`px-2 py-0.5 rounded-full text-[11px] font-semibold ${badge.cls}`}>
                            {badge.text}
                          </span>
                          <span className="text-xs font-semibold text-slate-900 dark:text-white truncate">
                            {item.client_name}
                          </span>
                          {item.company && (
                            <span className="text-xs text-slate-400 truncate">· {item.company}</span>
                          )}
                        </div>
                        <div className="text-sm font-medium text-slate-800 dark:text-slate-200">
                          {item.title}
                        </div>
                        <div className="text-xs text-slate-500 dark:text-slate-400 mt-0.5">
                          {item.reason} {item.date ? `(${item.date})` : ''}
                        </div>
                      </div>
                      <div className="flex items-center gap-2 shrink-0">
                        {item.whatsapp_url && (
                          <a
                            href={item.whatsapp_url}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-emerald-50 text-emerald-700 dark:bg-emerald-950/60 dark:text-emerald-300 text-xs font-semibold hover:bg-emerald-100 !no-underline"
                          >
                            <RiWhatsappLine size={15} /> WhatsApp
                          </a>
                        )}
                        <Link
                          to={item.link}
                          className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 text-xs font-semibold text-slate-700 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800 !no-underline"
                        >
                          Open <RiArrowRightLine size={13} />
                        </Link>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          {/* Right Rail: Quick Actions, Upcoming Festivals, Compliance Note */}
          <div className="lg:col-span-4 space-y-4">
            <div className="rounded-2xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 p-4 space-y-2.5">
              <h3 className="text-sm font-bold text-slate-900 dark:text-white">Quick Actions</h3>
              {[
                { to: '/checklists', label: labels.checklists || 'Checklists', sub: 'Track pending & received items', icon: <RiCheckboxCircleLine size={18} /> },
                { to: '/clients', label: 'Clients & Dates', sub: 'Manage renewals, birthdays & notes', icon: <RiCalendarCheckLine size={18} /> },
                { to: '/templates', label: 'Template Library', sub: 'Edit logo, colors & festival greetings', icon: <RiPaletteLine size={18} /> },
                { to: '/automations', label: 'Date Automations', sub: 'Auto-enroll into approved campaigns', icon: <RiTimerFlashLine size={18} /> },
                { to: '/email-health', label: 'Email Health', sub: 'Audit lists & sender inbox status', icon: <RiShieldCheckLine size={18} /> },
              ].map((q) => (
                <Link
                  key={q.to}
                  to={q.to}
                  className="flex items-center gap-3 p-2.5 rounded-xl border border-slate-100 dark:border-slate-800 hover:border-emerald-400 hover:bg-slate-50 dark:hover:bg-slate-800/40 transition !no-underline"
                >
                  <span className="text-emerald-600 dark:text-emerald-400 shrink-0">{q.icon}</span>
                  <div className="min-w-0 flex-1">
                    <div className="text-xs font-bold text-slate-900 dark:text-white">{q.label}</div>
                    <div className="text-[11px] text-slate-500 dark:text-slate-400 truncate">{q.sub}</div>
                  </div>
                  <RiArrowRightLine className="text-slate-400 shrink-0" size={14} />
                </Link>
              ))}
            </div>

            {data?.festivals_soon?.length > 0 && (
              <div className="rounded-2xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 p-4 space-y-2.5">
                <div className="flex items-center justify-between">
                  <h3 className="text-sm font-bold text-slate-900 dark:text-white">Upcoming Festivals</h3>
                  <Link to="/automations" className="text-[11px] font-semibold text-emerald-600 hover:underline">
                    Schedule →
                  </Link>
                </div>
                {data.festivals_soon.map((f) => (
                  <div key={f.key} className="flex items-center justify-between text-xs py-1.5 border-b last:border-0 border-slate-100 dark:border-slate-800">
                    <div>
                      <div className="font-semibold text-slate-800 dark:text-slate-200">{f.label}</div>
                      <div className="text-[11px] text-slate-400">{f.default_date}</div>
                    </div>
                    <span className="px-2 py-0.5 rounded-full bg-slate-100 dark:bg-slate-800 text-slate-700 dark:text-slate-300 font-semibold">
                      {f.days_away === 0 ? 'Today' : `${f.days_away}d`}
                    </span>
                  </div>
                ))}
              </div>
            )}

            {preset?.compliance_note && (
              <div className="rounded-2xl border border-slate-200 dark:border-slate-800 bg-slate-100/70 dark:bg-slate-900/60 p-4 text-xs text-slate-600 dark:text-slate-400">
                <div className="font-bold text-slate-800 dark:text-slate-200 mb-1">Workspace Safety Note</div>
                {preset.compliance_note}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
