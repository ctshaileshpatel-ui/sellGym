import { useCallback, useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  RiAddLine,
  RiAlertLine,
  RiArrowRightLine,
  RiCalendarCheckLine,
  RiCheckboxCircleLine,
  RiCloseLine,
  RiMailLine,
  RiPaletteLine,
  RiSendPlaneLine,
  RiShieldCheckLine,
  RiTimerFlashLine,
  RiUpload2Line,
  RiWhatsappLine,
  RiBarChartBoxLine,
  RiGlobalLine,
} from 'react-icons/ri';
import { api } from '../api';

const FILTERS = [
  { key: 'all', label: 'All' },
  { key: 'follow_up', label: 'Follow-Ups' },
  { key: 'renewal', label: 'Payments & Renewals' },
  { key: 'checklist', label: 'Checklists' },
  { key: 'celebration', label: 'Greetings' },
];

function kindBadge(item) {
  if (item.overdue) {
    return { text: 'Overdue', cls: 'bg-rose-50 text-rose-700 border border-rose-200' };
  }
  if (item.days_away === 0) {
    return { text: 'Today', cls: 'bg-amber-50 text-amber-700 border border-amber-200' };
  }
  if (item.kind === 'celebration') {
    return { text: 'Greeting', cls: 'bg-violet-50 text-violet-700 border border-violet-200' };
  }
  if (item.kind === 'checklist') {
    return { text: 'Checklist', cls: 'bg-sky-50 text-sky-700 border border-sky-200' };
  }
  return { text: 'Upcoming', cls: 'bg-emerald-50 text-emerald-700 border border-emerald-200' };
}

export default function TodayHub() {
  const [data, setData] = useState(null);
  const [automations, setAutomations] = useState([]);
  const [loading, setLoading] = useState(true);
  const [filter, setFilter] = useState('all');
  const [error, setError] = useState('');

  const load = useCallback(async () => {
    try {
      const [res, autoRes] = await Promise.all([
        api.get('/crm/today'),
        api.get('/crm/automations').catch(() => ({ items: [] })),
      ]);
      setData(res);
      setAutomations(autoRes?.items || []);
      setError('');
    } catch (err) {
      setError(err?.message || 'Could not load dashboard');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const items = useMemo(() => {
    const all = data?.action_items || [];
    if (filter === 'all') return all;
    return all.filter((it) => it.kind === filter);
  }, [data, filter]);

  const summary = data?.summary || {};
  const activeAutos = automations.filter((a) => a.enabled);

  return (
    <div className="min-h-0 flex-1 overflow-y-auto overflow-x-hidden w-full bg-[#F4F6FB]">
      <div className="max-w-7xl mx-auto p-4 sm:p-6 lg:p-8 pb-24 sm:pb-12 space-y-6">
        {/* Top Greeting Bar */}
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
          <div>
            <h1 className="text-2xl sm:text-3xl font-extrabold text-[#062056] tracking-tight">
              Dashboard
            </h1>
            <p className="text-sm text-slate-500 mt-0.5">
              One simple place for CRM contacts, branded animated emails, country-wise greetings, and payment follow-ups.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2.5 shrink-0">
            <Link
              to="/templates"
              className="inline-flex items-center gap-1.5 px-4 py-2.5 rounded-xl border border-slate-200 bg-white text-sm font-semibold text-[#062056] hover:bg-slate-50 shadow-sm !no-underline"
            >
              <RiPaletteLine size={16} />
              Design Template
            </Link>
            <Link
              to="/campaigns/add"
              className="inline-flex items-center gap-1.5 px-4 py-2.5 rounded-xl bg-[#062056] text-white text-sm font-bold hover:bg-[#0B2F70] shadow-sm !no-underline"
            >
              <RiAddLine size={17} />
              New Campaign
            </Link>
          </div>
        </div>

        {error && (
          <div className="flex items-start gap-2.5 p-3.5 rounded-2xl bg-rose-50 border border-rose-200 text-rose-800 text-sm">
            <RiAlertLine className="shrink-0 mt-0.5" size={18} />
            <div className="flex-1">{error}</div>
            <button type="button" onClick={() => setError('')}><RiCloseLine size={18} /></button>
          </div>
        )}

        {/* Approval Warning Banner */}
        {summary.automations_waiting_approval > 0 && (
          <div className="rounded-2xl border border-amber-200 bg-amber-50 px-4 py-3 flex flex-col sm:flex-row sm:items-center justify-between gap-2 text-sm text-amber-900">
            <div className="flex items-center gap-2">
              <RiAlertLine className="shrink-0" size={18} />
              <span>
                <strong>{summary.automations_waiting_approval}</strong> active automation
                {summary.automations_waiting_approval === 1 ? ' is' : 's are'} waiting for campaign approval before enrolling contacts.
              </span>
            </div>
            <Link to="/automations" className="font-bold underline shrink-0">
              Review →
            </Link>
          </div>
        )}

        {/* Ultra-Easy 4-Step Launch Strip (shows clearly for new accounts) */}
        {(summary.total_clients === 0 || summary.total_campaigns === 0) && !loading && (
          <div className="rounded-3xl border border-indigo-100 bg-white p-5 shadow-sm">
            <div className="text-xs font-extrabold uppercase tracking-wider text-indigo-600 mb-3">
              Quick 4-Step Setup
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
              {[
                { step: '1', title: 'Connect Inbox', desc: 'Gmail, M365 or SMTP', to: '/inboxes', icon: <RiMailLine size={16} /> },
                { step: '2', title: 'Add Contacts', desc: 'CSV upload or manual', to: '/leads', icon: <RiUpload2Line size={16} /> },
                { step: '3', title: 'Pick Animated Template', desc: 'Logo, colors & opt-out', to: '/templates', icon: <RiPaletteLine size={16} /> },
                { step: '4', title: 'Launch Sequence', desc: 'Visual flow & approve', to: '/campaigns', icon: <RiSendPlaneLine size={16} /> },
              ].map((s) => (
                <Link
                  key={s.step}
                  to={s.to}
                  className="flex items-start gap-3 p-3.5 rounded-2xl bg-[#F8FAFC] border border-slate-200/80 hover:border-[#062056] hover:bg-white transition !no-underline"
                >
                  <div className="w-7 h-7 rounded-lg bg-[#062056] text-[#84F500] text-xs font-extrabold flex items-center justify-center shrink-0">
                    {s.step}
                  </div>
                  <div className="min-w-0">
                    <div className="text-sm font-bold text-[#062056]">{s.title}</div>
                    <div className="text-xs text-slate-500">{s.desc}</div>
                  </div>
                </Link>
              ))}
            </div>
          </div>
        )}

        {/* Top Row: Quick Actions (2x2) + 3 Crisp KPI Stat Cards (Image 3 style) */}
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
          <div className="lg:col-span-5 rounded-3xl border border-slate-200/80 bg-white p-5 shadow-sm">
            <div className="mb-3.5">
              <h2 className="text-base font-bold text-[#062056]">Quick actions</h2>
              <p className="text-xs text-slate-500">Jump straight into your daily workflow.</p>
            </div>
            <div className="grid grid-cols-2 gap-3">
              <Link
                to="/campaigns/add"
                className="flex items-center gap-2.5 p-3 rounded-2xl border border-slate-200/80 bg-[#F8FAFC] hover:border-indigo-300 hover:bg-indigo-50/40 transition !no-underline"
              >
                <span className="w-9 h-9 rounded-xl bg-indigo-100 text-indigo-700 flex items-center justify-center shrink-0">
                  <RiSendPlaneLine size={18} />
                </span>
                <span className="text-xs font-bold text-slate-800">Create Campaign</span>
              </Link>
              <Link
                to="/leads"
                className="flex items-center gap-2.5 p-3 rounded-2xl border border-slate-200/80 bg-[#F8FAFC] hover:border-sky-300 hover:bg-sky-50/40 transition !no-underline"
              >
                <span className="w-9 h-9 rounded-xl bg-sky-100 text-sky-700 flex items-center justify-center shrink-0">
                  <RiUpload2Line size={18} />
                </span>
                <span className="text-xs font-bold text-slate-800">Import Contacts</span>
              </Link>
              <Link
                to="/templates"
                className="flex items-center gap-2.5 p-3 rounded-2xl border border-slate-200/80 bg-[#F8FAFC] hover:border-emerald-300 hover:bg-emerald-50/40 transition !no-underline"
              >
                <span className="w-9 h-9 rounded-xl bg-emerald-100 text-emerald-700 flex items-center justify-center shrink-0">
                  <RiPaletteLine size={18} />
                </span>
                <span className="text-xs font-bold text-slate-800">Design Template</span>
              </Link>
              <Link
                to="/analytics"
                className="flex items-center gap-2.5 p-3 rounded-2xl border border-slate-200/80 bg-[#F8FAFC] hover:border-rose-300 hover:bg-rose-50/40 transition !no-underline"
              >
                <span className="w-9 h-9 rounded-xl bg-rose-100 text-rose-700 flex items-center justify-center shrink-0">
                  <RiBarChartBoxLine size={18} />
                </span>
                <span className="text-xs font-bold text-slate-800">View Reports</span>
              </Link>
            </div>
          </div>

          <div className="lg:col-span-7 grid grid-cols-1 sm:grid-cols-3 gap-5">
            <Link
              to="/clients"
              className="rounded-3xl border border-slate-200/80 bg-white p-5 shadow-sm hover:border-[#062056]/40 transition flex flex-col justify-between !no-underline"
            >
              <div className="flex items-center justify-between text-xs font-semibold text-slate-500">
                <span>CRM Contacts</span>
                <RiCalendarCheckLine className="text-indigo-600" size={18} />
              </div>
              <div className="mt-4">
                <div className="text-3xl font-extrabold text-[#062056]">{summary.total_clients ?? 0}</div>
                <div className="text-xs text-slate-500 mt-1">{summary.due_followups ?? 0} follow-ups due today</div>
              </div>
            </Link>

            <Link
              to="/automations"
              className="rounded-3xl border border-slate-200/80 bg-white p-5 shadow-sm hover:border-[#062056]/40 transition flex flex-col justify-between !no-underline"
            >
              <div className="flex items-center justify-between text-xs font-semibold text-slate-500">
                <span>Payments &amp; Renewals</span>
                <RiTimerFlashLine className="text-amber-600" size={18} />
              </div>
              <div className="mt-4">
                <div className="text-3xl font-extrabold text-[#062056]">{summary.upcoming_renewals_7d ?? 0}</div>
                <div className="text-xs text-slate-500 mt-1">Due within next 7 days</div>
              </div>
            </Link>

            <Link
              to="/email-health"
              className="rounded-3xl border border-slate-200/80 bg-white p-5 shadow-sm hover:border-[#062056]/40 transition flex flex-col justify-between !no-underline"
            >
              <div className="flex items-center justify-between text-xs font-semibold text-slate-500">
                <span>Opt-Out Safety</span>
                <RiShieldCheckLine className="text-emerald-600" size={18} />
              </div>
              <div className="mt-4">
                <div className="text-xl font-extrabold text-emerald-700">Always On</div>
                <div className="text-xs text-slate-500 mt-1">Visible unsubscribe link enforced</div>
              </div>
            </Link>
          </div>
        </div>

        {/* Bottom Split: Action Queue + Active Automations & Country Festivals */}
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start">
          {/* Action Queue */}
          <div className="lg:col-span-8 rounded-3xl border border-slate-200/80 bg-white shadow-sm overflow-hidden">
            <div className="p-5 border-b border-slate-100 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
              <div>
                <h2 className="text-base font-bold text-[#062056]">Today&apos;s Queue ({items.length})</h2>
                <p className="text-xs text-slate-500">Follow-ups, renewals, checklists &amp; celebrations due soon.</p>
              </div>
              <div className="flex flex-wrap gap-1.5">
                {FILTERS.map((f) => (
                  <button
                    key={f.key}
                    type="button"
                    onClick={() => setFilter(f.key)}
                    className={`px-3 py-1 rounded-full text-xs font-semibold border transition ${
                      filter === f.key
                        ? 'bg-[#062056] text-white border-[#062056]'
                        : 'bg-white text-slate-600 border-slate-200 hover:border-slate-300'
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
              <div className="p-10 text-center space-y-2">
                <RiCheckboxCircleLine className="mx-auto text-emerald-500" size={34} />
                <div className="text-sm font-bold text-slate-800">
                  {summary.total_clients === 0
                    ? 'Ready for your first contacts'
                    : 'All caught up for the next 7 days'}
                </div>
                <p className="text-xs text-slate-500 max-w-md mx-auto">
                  {summary.total_clients === 0
                    ? 'Import a CSV in Contacts CSV or add key dates (renewal, payment due, birthday) in CRM & Dates.'
                    : 'No overdue follow-ups, renewals, or checklists match this filter.'}
                </p>
              </div>
            ) : (
              <div className="divide-y divide-slate-100">
                {items.map((item) => {
                  const badge = kindBadge(item);
                  return (
                    <div key={item.id} className="p-4 sm:px-5 flex flex-col sm:flex-row sm:items-center justify-between gap-3 hover:bg-slate-50/80 transition">
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-2 mb-1">
                          <span className={`px-2 py-0.5 rounded-full text-[11px] font-semibold ${badge.cls}`}>
                            {badge.text}
                          </span>
                          <span className="text-xs font-bold text-[#062056] truncate">
                            {item.client_name}
                          </span>
                          {item.company && (
                            <span className="text-xs text-slate-400 truncate">· {item.company}</span>
                          )}
                        </div>
                        <div className="text-sm font-semibold text-slate-800">{item.title}</div>
                        <div className="text-xs text-slate-500 mt-0.5">
                          {item.reason} {item.date ? `(${item.date})` : ''}
                        </div>
                      </div>
                      <div className="flex items-center gap-2 shrink-0">
                        {item.whatsapp_url && (
                          <a
                            href={item.whatsapp_url}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl bg-emerald-50 border border-emerald-200 text-emerald-700 text-xs font-semibold hover:bg-emerald-100 !no-underline"
                          >
                            <RiWhatsappLine size={15} /> WhatsApp
                          </a>
                        )}
                        <Link
                          to={item.link}
                          className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl border border-slate-200 bg-white text-xs font-semibold text-slate-700 hover:bg-slate-100 !no-underline"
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

          {/* Right Rail: Active Automations + Country-Wise Upcoming Festivals */}
          <div className="lg:col-span-4 space-y-5">
            <div className="rounded-3xl border border-slate-200/80 bg-white p-5 shadow-sm space-y-3">
              <div className="flex items-center justify-between">
                <h3 className="text-base font-bold text-[#062056]">Active Automations</h3>
                <span className="text-xs font-bold px-2 py-0.5 rounded-full bg-indigo-50 text-indigo-700">
                  {activeAutos.length} live
                </span>
              </div>
              {activeAutos.length === 0 ? (
                <p className="text-xs text-slate-500">
                  No automations enabled yet. Create a country-wise festival greeting or payment follow-up rule.
                </p>
              ) : (
                <div className="space-y-2.5">
                  {activeAutos.slice(0, 4).map((a) => (
                    <div key={a.id} className="p-3 rounded-2xl bg-[#F8FAFC] border border-slate-100">
                      <div className="text-xs font-bold text-slate-900 truncate">{a.name}</div>
                      <div className="text-[11px] text-slate-500 mt-0.5 flex items-center justify-between gap-2">
                        <span>{a.country_filter ? `Country: ${a.country_filter}` : 'All countries'}</span>
                        <span className={a.campaign_authorized ? 'text-emerald-600 font-semibold' : 'text-amber-600 font-semibold'}>
                          {a.campaign_authorized ? 'Ready' : 'Needs approval'}
                        </span>
                      </div>
                    </div>
                  ))}
                </div>
              )}
              <Link
                to="/automations"
                className="block w-full text-center py-2.5 rounded-2xl bg-[#062056] text-white text-xs font-bold hover:bg-[#0B2F70] !no-underline"
              >
                Manage Automations
              </Link>
            </div>

            {data?.festivals_soon?.length > 0 && (
              <div className="rounded-3xl border border-slate-200/80 bg-white p-5 shadow-sm space-y-3">
                <div className="flex items-center justify-between">
                  <h3 className="text-base font-bold text-[#062056] flex items-center gap-1.5">
                    <RiGlobalLine size={16} className="text-indigo-600" />
                    Upcoming Festivals
                  </h3>
                  <Link to="/automations" className="text-xs font-semibold text-indigo-600 hover:underline">
                    Schedule →
                  </Link>
                </div>
                {data.festivals_soon.map((f) => (
                  <div key={f.key} className="flex items-center justify-between text-xs py-2 border-b last:border-0 border-slate-100">
                    <div>
                      <div className="font-bold text-slate-800">{f.label}</div>
                      <div className="text-[11px] text-slate-400">{f.default_date}</div>
                    </div>
                    <span className="px-2.5 py-0.5 rounded-full bg-slate-100 text-slate-700 font-semibold">
                      {f.days_away === 0 ? 'Today' : `${f.days_away}d`}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
