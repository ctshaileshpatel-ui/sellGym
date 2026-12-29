import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  RiCalendarCheckLine,
  RiSearchLine,
  RiRefreshLine,
  RiGiftLine,
  RiTimeLine,
  RiAlertLine,
  RiArrowRightLine,
} from 'react-icons/ri';
import { api } from '../api';
import { stageBadgeMeta } from '../components/ClientCrmCard';

const EVENT_META = {
  renewal: { label: 'Renewal', cls: 'bg-amber-100 text-amber-800 border-amber-200', icon: RiTimeLine },
  follow_up: { label: 'Follow-Up', cls: 'bg-sky-100 text-sky-800 border-sky-200', icon: RiCalendarCheckLine },
  birthday: { label: 'Birthday', cls: 'bg-pink-100 text-pink-800 border-pink-200', icon: RiGiftLine },
  anniversary: { label: 'Anniversary', cls: 'bg-violet-100 text-violet-800 border-violet-200', icon: RiGiftLine },
};

export default function ClientDates() {
  const [days, setDays] = useState(30);
  const [upcoming, setUpcoming] = useState(null);
  const [clients, setClients] = useState({ total: 0, items: [], available_tags: [] });
  const [filters, setFilters] = useState({ q: '', stage: '', tag: '', preset: '' });
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const params = new URLSearchParams();
      if (filters.q.trim()) params.set('q', filters.q.trim());
      if (filters.stage) params.set('stage', filters.stage);
      if (filters.tag) params.set('tag', filters.tag);
      if (filters.preset) params.set('preset', filters.preset);

      const [up, cl] = await Promise.all([
        api.get(`/crm/upcoming?days=${days}`),
        api.get(`/crm/clients?${params.toString()}`),
      ]);
      setUpcoming(up);
      setClients(cl || { total: 0, items: [], available_tags: [] });
      setError('');
    } catch (err) {
      setError(err?.message || 'Could not load Client CRM data');
    } finally {
      setLoading(false);
    }
  }, [days, filters]);

  useEffect(() => {
    loadData();
  }, [loadData]);

  const sc = upcoming?.stage_counts || {};
  const events = upcoming?.events || [];

  return (
    <div className="min-h-0 flex-1 overflow-y-auto overflow-x-hidden w-full">
      <div className="max-w-7xl mx-auto p-4 sm:p-6 lg:p-8 pb-24 sm:pb-12 space-y-6">
        {/* Header */}
        <div className="rounded-2xl bg-gradient-to-r from-[#062056] via-[#0B2F70] to-[#0A2558] text-white p-5 sm:p-6 shadow-sm">
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
            <div>
              <div className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-white/15 text-[#84F500] text-xs font-semibold mb-2">
                <RiCalendarCheckLine size={14} /> SMART CLIENT CRM &amp; RETENTION
              </div>
              <h1 className="text-2xl sm:text-3xl font-bold tracking-tight">Clients &amp; Upcoming Dates</h1>
              <p className="text-slate-200 text-xs sm:text-sm mt-1 max-w-2xl">
                Track client stages, tags, renewal deadlines, birthdays, anniversaries, and follow-up dates across agencies, accounting firms, insurance/AMC, and clinics.
              </p>
            </div>
            <div className="flex items-center gap-2 shrink-0">
              <select
                value={days}
                onChange={(e) => setDays(Number(e.target.value))}
                className="px-3 py-2 rounded-xl bg-white/15 border border-white/20 text-white text-xs sm:text-sm font-semibold"
              >
                <option value={7} className="text-slate-900">Next 7 days</option>
                <option value={30} className="text-slate-900">Next 30 days</option>
                <option value={90} className="text-slate-900">Next 90 days</option>
              </select>
              <button
                type="button"
                onClick={loadData}
                disabled={loading}
                className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-[#84F500] text-[#062056] text-xs sm:text-sm font-semibold hover:opacity-90"
              >
                <RiRefreshLine size={15} /> Refresh
              </button>
            </div>
          </div>
        </div>

        {error && (
          <div className="px-4 py-3 rounded-xl bg-rose-50 border border-rose-200 text-rose-800 text-sm">
            {error}
          </div>
        )}

        {/* Stage Counts */}
        <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3">
          {[
            ['Active', sc.active ?? 0, 'active'],
            ['Renewal Due', sc.renewal_due ?? 0, 'renewal_due'],
            ['Follow-Up', sc.follow_up ?? 0, 'follow_up'],
            ['At Risk', sc.at_risk ?? 0, 'at_risk'],
            ['Past Client', sc.past_client ?? 0, 'past_client'],
            ['Prospect', sc.prospect ?? 0, 'prospect'],
          ].map(([label, val, st]) => (
            <button
              key={st}
              type="button"
              onClick={() => setFilters((f) => ({ ...f, stage: f.stage === st ? '' : st }))}
              className={`text-left p-3.5 rounded-xl border transition shadow-sm ${
                filters.stage === st
                  ? 'border-[#062056] bg-sky-50'
                  : 'border-slate-200 bg-white hover:border-slate-300'
              }`}
            >
              <div className="text-xs font-semibold text-slate-500">{label}</div>
              <div className="text-2xl font-bold text-slate-900 tabular-nums mt-0.5">{val}</div>
            </button>
          ))}
        </div>

        {/* Upcoming Dates & Follow-Ups */}
        <div className="bg-white rounded-xl border border-slate-200 p-4 sm:p-5 shadow-sm space-y-3">
          <h2 className="text-base font-semibold text-slate-900">
            Upcoming Renewals, Follow-Ups &amp; Occasions ({events.length})
          </h2>
          {events.length === 0 ? (
            <p className="text-xs text-slate-500 py-4">
              No dates scheduled in the next {days} days. Open any client profile below to add renewal dates, birthdays, anniversaries, or follow-up dates.
            </p>
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
              {events.map((ev, idx) => {
                const meta = EVENT_META[ev.event_type] || EVENT_META.follow_up;
                const Icon = ev.overdue ? RiAlertLine : meta.icon;
                return (
                  <Link
                    key={`${ev.lead_id}-${ev.event_type}-${idx}`}
                    to={`/leads/${ev.lead_id}`}
                    className="p-3.5 rounded-xl border border-slate-200 hover:border-[#0B2F70] transition bg-slate-50/50 space-y-2 no-underline hover:no-underline"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full border text-[11px] font-semibold ${ev.overdue ? 'bg-rose-100 text-rose-800 border-rose-200' : meta.cls}`}>
                        <Icon size={12} /> {ev.overdue ? `Overdue ${meta.label}` : meta.label}
                      </span>
                      <span className="text-xs font-semibold text-slate-600 tabular-nums">
                        {ev.days_away === 0
                          ? 'Today'
                          : ev.days_away < 0
                          ? `${Math.abs(ev.days_away)}d ago`
                          : `In ${ev.days_away}d`}
                      </span>
                    </div>
                    <div>
                      <div className="font-semibold text-sm text-slate-900 truncate">{ev.name}</div>
                      <div className="text-xs text-slate-500 truncate">
                        {[ev.company, ev.deal_value].filter(Boolean).join(' · ') || ev.email}
                      </div>
                    </div>
                    <div className="text-[11px] text-slate-400 flex items-center justify-between">
                      <span>{ev.date}</span>
                      <span className="inline-flex items-center gap-1 text-[#0B2F70] font-semibold">Open <RiArrowRightLine size={12} /></span>
                    </div>
                  </Link>
                );
              })}
            </div>
          )}
        </div>

        {/* Client Directory */}
        <div className="bg-white rounded-xl border border-slate-200 p-4 sm:p-5 shadow-sm space-y-4">
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
            <h2 className="text-base font-semibold text-slate-900">Client Directory ({clients.total})</h2>
            <div className="flex flex-wrap gap-2">
              <div className="relative">
                <RiSearchLine className="absolute left-2.5 top-2.5 text-slate-400" size={14} />
                <input
                  type="text"
                  placeholder="Search name, company, email..."
                  value={filters.q}
                  onChange={(e) => setFilters({ ...filters, q: e.target.value })}
                  className="pl-8 pr-3 py-1.5 rounded-lg border border-slate-300 text-xs"
                />
              </div>
              <select
                value={filters.preset}
                onChange={(e) => setFilters({ ...filters, preset: e.target.value })}
                className="px-2.5 py-1.5 rounded-lg border border-slate-300 text-xs"
              >
                <option value="">All Business Types</option>
                <option value="agency">Agency</option>
                <option value="accounting">CA / Accounting</option>
                <option value="insurance_amc">Insurance / AMC</option>
                <option value="clinic">Private Clinic</option>
                <option value="general">General</option>
              </select>
              {clients.available_tags?.length > 0 && (
                <select
                  value={filters.tag}
                  onChange={(e) => setFilters({ ...filters, tag: e.target.value })}
                  className="px-2.5 py-1.5 rounded-lg border border-slate-300 text-xs"
                >
                  <option value="">All Tags</option>
                  {clients.available_tags.map((t) => (
                    <option key={t} value={t}>{t}</option>
                  ))}
                </select>
              )}
            </div>
          </div>

          <div className="overflow-x-auto">
            <table className="min-w-[760px] w-full text-xs sm:text-sm">
              <thead className="bg-slate-50 text-xs font-semibold text-slate-600">
                <tr>
                  <th className="p-3">Client</th>
                  <th className="p-3">Stage</th>
                  <th className="p-3">Tags</th>
                  <th className="p-3">Renewal</th>
                  <th className="p-3">Next Follow-Up</th>
                  <th className="p-3">Value</th>
                  <th className="p-3 text-right">Profile</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {clients.items.length === 0 ? (
                  <tr>
                    <td colSpan={7} className="p-8 text-center text-slate-500 text-sm">
                      No clients match these filters yet.
                    </td>
                  </tr>
                ) : (
                  clients.items.map((c) => {
                    const sm = stageBadgeMeta(c.client_stage);
                    return (
                      <tr key={c.id} className="hover:bg-slate-50">
                        <td className="p-3">
                          <div className="font-semibold text-slate-900">{c.name || c.email}</div>
                          <div className="text-xs text-slate-500">{c.company || c.email}</div>
                        </td>
                        <td className="p-3">
                          <span className={`px-2 py-0.5 rounded-full border text-[11px] font-semibold whitespace-nowrap ${sm.cls}`}>
                            {sm.label}
                          </span>
                        </td>
                        <td className="p-3">
                          <div className="flex flex-wrap gap-1">
                            {(c.tags || []).slice(0, 3).map((t) => (
                              <span key={t} className="px-2 py-0.5 rounded bg-slate-100 text-slate-700 text-[11px]">{t}</span>
                            ))}
                          </div>
                        </td>
                        <td className="p-3 text-xs tabular-nums text-slate-700">{c.renewal_date || '—'}</td>
                        <td className="p-3 text-xs tabular-nums text-slate-700">{c.next_followup_date || '—'}</td>
                        <td className="p-3 text-xs text-slate-700">{c.deal_value || '—'}</td>
                        <td className="p-3 text-right">
                          <Link
                            to={`/leads/${c.id}`}
                            className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-slate-300 text-xs font-semibold text-[#0B2F70] hover:bg-slate-100 no-underline hover:no-underline"
                          >
                            Open →
                          </Link>
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </div>
  );
}
