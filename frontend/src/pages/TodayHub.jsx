import { useCallback, useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  AreaChart,
  Area,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ResponsiveContainer,
} from 'recharts';
import {
  RiAddLine,
  RiAlertLine,
  RiArrowRightLine,
  RiBarChartBoxLine,
  RiCheckboxCircleLine,
  RiCloseLine,
  RiContactsLine,
  RiGlobalLine,
  RiMailCheckLine,
  RiMailLine,
  RiPaletteLine,
  RiSendPlaneLine,
  RiShieldCheckLine,
  RiTimerFlashLine,
  RiUpload2Line,
  RiUserHeartLine,
} from 'react-icons/ri';
import { api } from '../api';
import { useAuth } from '../context/AuthContext';

const QUEUE_FILTERS = [
  { key: 'all', label: 'All' },
  { key: 'follow_up', label: 'Follow-Ups' },
  { key: 'renewal', label: 'Payments' },
  { key: 'checklist', label: 'Checklists' },
  { key: 'celebration', label: 'Greetings' },
];

const RANGE_OPTIONS = [
  { days: 7, label: '7D' },
  { days: 14, label: '14D' },
  { days: 30, label: '30D' },
];

function isoDate(d) {
  return d.toISOString().slice(0, 10);
}

function shortDay(str) {
  if (!str) return '';
  const dt = new Date(`${str}T00:00:00`);
  if (Number.isNaN(dt.getTime())) return str.slice(5);
  return dt.toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
}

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

function campaignStatusBadge(c) {
  const st = (c?.status || '').toLowerCase();
  const app = (c?.approval_status || '').toLowerCase();
  if (app === 'draft' || app === 'pending_approval') {
    return { label: app === 'pending_approval' ? 'Pending Approval' : 'Draft', cls: 'bg-amber-50 text-amber-700 border border-amber-200' };
  }
  if (st === 'active' || st === 'running') {
    return { label: 'Live', cls: 'bg-emerald-50 text-emerald-700 border border-emerald-200' };
  }
  if (st === 'paused') {
    return { label: 'Paused', cls: 'bg-slate-100 text-slate-600 border border-slate-200' };
  }
  if (st === 'completed') {
    return { label: 'Completed', cls: 'bg-sky-50 text-sky-700 border border-sky-200' };
  }
  return { label: st || 'Draft', cls: 'bg-slate-100 text-slate-600 border border-slate-200' };
}

function HealthGauge({ score, status }) {
  const hasScore = typeof score === 'number' && !Number.isNaN(score);
  const clamped = hasScore ? Math.max(0, Math.min(100, score)) : 0;
  const radius = 58;
  const circumference = Math.PI * radius;
  const offset = circumference - (clamped / 100) * circumference;

  const strokeColor = !hasScore
    ? '#CBD5E1'
    : clamped >= 80
      ? '#4EA600'
      : clamped >= 55
        ? '#D97706'
        : '#DC2626';

  const statusMeta = !hasScore
    ? { text: 'No Data Yet', cls: 'text-slate-500' }
    : status === 'HEALTHY' || clamped >= 80
      ? { text: 'Healthy', cls: 'text-emerald-700' }
      : status === 'WARNING' || clamped >= 55
        ? { text: 'Needs Attention', cls: 'text-amber-700' }
        : { text: 'Critical', cls: 'text-rose-700' };

  return (
    <div className="flex flex-col items-center justify-center py-2">
      <div className="relative w-44 h-24">
        <svg viewBox="0 0 140 80" className="w-full h-full overflow-visible">
          <path
            d="M 12 72 A 58 58 0 0 1 128 72"
            fill="none"
            stroke="#E2E8F0"
            strokeWidth="12"
            strokeLinecap="round"
          />
          <path
            d="M 12 72 A 58 58 0 0 1 128 72"
            fill="none"
            stroke={strokeColor}
            strokeWidth="12"
            strokeLinecap="round"
            strokeDasharray={circumference}
            strokeDashoffset={offset}
            style={{ transition: 'stroke-dashoffset 0.6s ease' }}
          />
        </svg>
        <div className="absolute inset-x-0 bottom-0 text-center leading-tight">
          <div className="text-3xl font-extrabold text-[#062056]">
            {hasScore ? `${clamped}` : '—'}
            {hasScore && <span className="text-sm font-semibold text-slate-400">/100</span>}
          </div>
          <div className={`text-[11px] font-bold ${statusMeta.cls}`}>{statusMeta.text}</div>
        </div>
      </div>
    </div>
  );
}

function MiniBars({ values, color = '#062056' }) {
  const slice = values.slice(-10);
  if (slice.length === 0) return null;
  const max = Math.max(1, ...slice);
  return (
    <div className="flex items-end gap-1 h-9">
      {slice.map((v, idx) => (
        <div
          key={idx}
          className="flex-1 rounded-sm transition-all"
          style={{
            height: `${Math.max(v > 0 ? 18 : 8, Math.round((v / max) * 100))}%`,
            backgroundColor: v > 0 ? color : '#E2E8F0',
            opacity: v > 0 ? 0.85 : 0.7,
          }}
        />
      ))}
    </div>
  );
}

function ChartTooltip({ active, payload, label }) {
  if (!active || !payload?.length) return null;
  return (
    <div className="rounded-xl bg-[#062056] text-white px-3.5 py-2.5 shadow-xl border border-white/10 text-xs space-y-1">
      <div className="font-bold text-[#84F500] mb-1">{shortDay(label)}</div>
      {payload.map((entry) => (
        <div key={entry.dataKey} className="flex items-center justify-between gap-5">
          <span className="flex items-center gap-1.5 text-slate-200">
            <span className="w-2 h-2 rounded-full" style={{ backgroundColor: entry.color }} />
            {entry.name}
          </span>
          <span className="font-bold tabular-nums">{entry.value ?? 0}</span>
        </div>
      ))}
    </div>
  );
}

export default function TodayHub() {
  const { user } = useAuth();
  const [rangeDays, setRangeDays] = useState(14);
  const [data, setData] = useState(null);
  const [automations, setAutomations] = useState([]);
  const [daily, setDaily] = useState([]);
  const [health, setHealth] = useState(null);
  const [campaigns, setCampaigns] = useState([]);
  const [campaignTotal, setCampaignTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [filter, setFilter] = useState('all');
  const [error, setError] = useState('');

  const load = useCallback(async (days) => {
    const end = new Date();
    const start = new Date();
    start.setDate(end.getDate() - (days - 1));
    const startStr = isoDate(start);
    const endStr = isoDate(end);

    try {
      const [todayRes, autoRes, analyticsRes, healthRes, campRes] = await Promise.all([
        api.get('/crm/today'),
        api.get('/crm/automations').catch(() => ({ items: [] })),
        api.get(`/analytics/summary?start_date=${startStr}&end_date=${endStr}`).catch(() => []),
        api.get(`/email-health/overview?days=${days}&skip_dns=true`).catch(() => null),
        api.get('/campaigns?page=1&page_size=5').catch(() => ({ items: [], total: 0 })),
      ]);
      setData(todayRes);
      setAutomations(autoRes?.items || []);
      setDaily(Array.isArray(analyticsRes) ? analyticsRes : []);
      setHealth(healthRes);
      setCampaigns(campRes?.items || []);
      setCampaignTotal(campRes?.total ?? (campRes?.items?.length || 0));
      setError('');
    } catch (err) {
      setError(err?.message || 'Could not load dashboard');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load(rangeDays);
  }, [load, rangeDays]);

  const items = useMemo(() => {
    const all = data?.action_items || [];
    if (filter === 'all') return all;
    return all.filter((it) => it.kind === filter);
  }, [data, filter]);

  const kpis = useMemo(() => {
    const sent = daily.reduce((acc, r) => acc + Number(r.sent || 0), 0);
    const uniqueOpens = daily.reduce((acc, r) => acc + Number(r.unique_opens || 0), 0);
    const uniqueClicks = daily.reduce((acc, r) => acc + Number(r.unique_clicks || 0), 0);
    const replies = daily.reduce((acc, r) => acc + Number(r.total_replies || 0), 0);
    const openRate = sent > 0 ? Math.min(100, (uniqueOpens / sent) * 100) : 0;
    const replyRate = sent > 0 ? Math.min(100, (replies / sent) * 100) : 0;
    return {
      sent,
      uniqueOpens,
      uniqueClicks,
      replies,
      openRate,
      replyRate,
      sentSeries: daily.map((r) => Number(r.sent || 0)),
      replySeries: daily.map((r) => Number(r.total_replies || 0)),
    };
  }, [daily]);

  // Fill every calendar day in range so the chart axis is continuous without fabricating activity
  const chartData = useMemo(() => {
    const map = new Map(daily.map((r) => [r.date, r]));
    const out = [];
    const end = new Date();
    for (let i = rangeDays - 1; i >= 0; i -= 1) {
      const d = new Date(end);
      d.setDate(end.getDate() - i);
      const key = isoDate(d);
      const row = map.get(key);
      out.push({
        date: key,
        label: shortDay(key),
        sent: Number(row?.sent || 0),
        opens: Number(row?.unique_opens || 0),
        replies: Number(row?.total_replies || 0),
      });
    }
    return out;
  }, [daily, rangeDays]);

  const hasChartActivity = kpis.sent > 0 || kpis.uniqueOpens > 0 || kpis.replies > 0;
  const summary = data?.summary || {};
  const activeAutos = automations.filter((a) => a.enabled);
  const firstName = (user?.full_name || user?.username || '').split(' ')[0];

  const primaryScore =
    health?.scores?.campaign_health?.score !== null && health?.scores?.campaign_health?.score !== undefined
      ? health.scores.campaign_health
      : health?.scores?.recipient_list?.score !== null && health?.scores?.recipient_list?.score !== undefined
        ? health.scores.recipient_list
        : health?.scores?.sender_inboxes || { score: null, status: 'UNKNOWN', label: 'No data yet' };

  const rc = health?.recipient_counts || {};
  const rcTotal = Math.max(0, Number(rc.total || 0));
  const rcPct = (v) => (rcTotal > 0 ? Math.round((Number(v || 0) / rcTotal) * 100) : 0);
  const inboxCounts = health?.inbox_counts || {};

  return (
    <div className="min-h-0 flex-1 overflow-y-auto overflow-x-hidden w-full bg-[#F4F6FB]">
      <div className="max-w-7xl mx-auto p-4 sm:p-6 lg:p-8 pb-24 sm:pb-12 space-y-5">
        {/* Executive Header */}
        <div className="rounded-3xl bg-white border border-slate-200/80 shadow-[0_1px_3px_rgba(6,32,86,0.04)] p-5 sm:p-6 flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4">
          <div className="min-w-0">
            <div className="inline-flex items-center gap-2 px-2.5 py-0.5 rounded-full bg-[#84F500]/20 text-[#062056] text-[11px] font-bold mb-2">
              <span className="w-1.5 h-1.5 rounded-full bg-[#4EA600]" />
              Live Workspace Overview
            </div>
            <h1 className="text-2xl sm:text-3xl font-extrabold text-[#062056] tracking-tight">
              {firstName ? `Welcome back, ${firstName}` : 'Dashboard'}
            </h1>
            <p className="text-xs sm:text-sm text-slate-500 mt-1">
              Campaign sending, genuine human replies, deliverability health, and upcoming client follow-ups.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2.5 shrink-0">
            <div className="inline-flex items-center rounded-xl bg-slate-100 p-1 border border-slate-200/70">
              {RANGE_OPTIONS.map((opt) => (
                <button
                  key={opt.days}
                  type="button"
                  onClick={() => setRangeDays(opt.days)}
                  className={`px-3 py-1.5 rounded-lg text-xs font-bold transition ${
                    rangeDays === opt.days
                      ? 'bg-[#062056] text-white shadow-sm'
                      : 'text-slate-600 hover:text-[#062056]'
                  }`}
                >
                  {opt.label}
                </button>
              ))}
            </div>
            <Link
              to="/templates"
              className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl border border-slate-200 bg-white text-xs sm:text-sm font-semibold text-[#062056] hover:bg-slate-50 shadow-sm !no-underline"
            >
              <RiPaletteLine size={16} />
              Template Studio
            </Link>
            <Link
              to="/campaigns/add"
              className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-[#062056] text-white text-xs sm:text-sm font-bold hover:bg-[#0B2F70] shadow-sm !no-underline"
            >
              <RiAddLine size={17} className="text-[#84F500]" />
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

        {summary.automations_waiting_approval > 0 && (
          <div className="rounded-2xl border border-amber-200 bg-amber-50 px-4 py-3 flex flex-col sm:flex-row sm:items-center justify-between gap-2 text-xs sm:text-sm text-amber-900">
            <div className="flex items-center gap-2">
              <RiAlertLine className="shrink-0 text-amber-600" size={18} />
              <span>
                <strong>{summary.automations_waiting_approval}</strong> active automation
                {summary.automations_waiting_approval === 1 ? ' is' : 's are'} waiting for explicit campaign approval before sending.
              </span>
            </div>
            <Link to="/automations" className="font-bold underline shrink-0 text-amber-900">
              Review →
            </Link>
          </div>
        )}

        {/* Quick 4-Step Launch Strip for brand-new workspaces */}
        {(summary.total_clients === 0 || campaignTotal === 0) && !loading && (
          <div className="rounded-3xl border border-[#062056]/10 bg-white p-5 shadow-sm">
            <div className="flex items-center justify-between mb-3">
              <div className="text-xs font-extrabold uppercase tracking-wider text-[#062056]">
                Quick 4-Step Launch
              </div>
              <span className="text-[11px] font-semibold text-slate-500">Takes under 5 minutes</span>
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
              {[
                { step: '1', title: 'Connect Inbox', desc: 'Gmail, M365 or SMTP', to: '/inboxes' },
                { step: '2', title: 'Import Contacts', desc: 'CSV upload or manual', to: '/leads' },
                { step: '3', title: 'Design Template', desc: 'Upload logo & brand colors', to: '/templates' },
                { step: '4', title: 'Approve & Launch', desc: 'Visual sequence builder', to: '/campaigns' },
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

        {/* Top Bento Row: Quick Actions + 3 Live KPI Cards */}
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
          {/* Quick Actions */}
          <div className="lg:col-span-4 rounded-3xl border border-slate-200/80 bg-white p-5 shadow-[0_1px_3px_rgba(6,32,86,0.04)]">
            <div className="mb-3.5">
              <h2 className="text-sm font-extrabold text-[#062056]">Quick actions</h2>
              <p className="text-xs text-slate-500">Jump straight into daily work.</p>
            </div>
            <div className="grid grid-cols-2 gap-2.5">
              <Link
                to="/campaigns/add"
                className="flex flex-col gap-2 p-3 rounded-2xl border border-slate-200/80 bg-[#F8FAFC] hover:border-[#062056]/40 hover:bg-white transition !no-underline"
              >
                <span className="w-9 h-9 rounded-xl bg-indigo-100 text-indigo-700 flex items-center justify-center">
                  <RiSendPlaneLine size={18} />
                </span>
                <span className="text-xs font-bold text-slate-800">Create Campaign</span>
              </Link>
              <Link
                to="/leads"
                className="flex flex-col gap-2 p-3 rounded-2xl border border-slate-200/80 bg-[#F8FAFC] hover:border-[#062056]/40 hover:bg-white transition !no-underline"
              >
                <span className="w-9 h-9 rounded-xl bg-sky-100 text-sky-700 flex items-center justify-center">
                  <RiUpload2Line size={18} />
                </span>
                <span className="text-xs font-bold text-slate-800">Import Contacts</span>
              </Link>
              <Link
                to="/templates"
                className="flex flex-col gap-2 p-3 rounded-2xl border border-slate-200/80 bg-[#F8FAFC] hover:border-[#062056]/40 hover:bg-white transition !no-underline"
              >
                <span className="w-9 h-9 rounded-xl bg-emerald-100 text-emerald-700 flex items-center justify-center">
                  <RiPaletteLine size={18} />
                </span>
                <span className="text-xs font-bold text-slate-800">Design Template</span>
              </Link>
              <Link
                to="/analytics"
                className="flex flex-col gap-2 p-3 rounded-2xl border border-slate-200/80 bg-[#F8FAFC] hover:border-[#062056]/40 hover:bg-white transition !no-underline"
              >
                <span className="w-9 h-9 rounded-xl bg-amber-100 text-amber-700 flex items-center justify-center">
                  <RiBarChartBoxLine size={18} />
                </span>
                <span className="text-xs font-bold text-slate-800">View Reports</span>
              </Link>
            </div>
          </div>

          {/* 3 Real KPI Cards */}
          <div className="lg:col-span-8 grid grid-cols-1 sm:grid-cols-3 gap-5">
            {/* Emails Sent */}
            <Link
              to="/analytics"
              className="rounded-3xl border border-slate-200/80 bg-white p-5 shadow-[0_1px_3px_rgba(6,32,86,0.04)] hover:border-[#062056]/40 transition flex flex-col justify-between gap-4 !no-underline"
            >
              <div className="flex items-center justify-between">
                <span className="text-xs font-bold text-slate-500">Emails Sent ({rangeDays}d)</span>
                <span className="w-8 h-8 rounded-xl bg-[#062056]/5 text-[#062056] flex items-center justify-center">
                  <RiMailLine size={16} />
                </span>
              </div>
              <div className="space-y-2">
                <div className="flex items-baseline justify-between gap-2">
                  <span className="text-3xl font-extrabold text-[#062056] tabular-nums">
                    {kpis.sent.toLocaleString()}
                  </span>
                  <span className="px-2 py-0.5 rounded-full bg-emerald-50 text-emerald-700 text-[11px] font-bold border border-emerald-200/70">
                    {kpis.sent > 0 ? `${kpis.openRate.toFixed(1)}% open` : 'Ready'}
                  </span>
                </div>
                <MiniBars values={kpis.sentSeries} color="#062056" />
              </div>
            </Link>

            {/* Unique Human Replies */}
            <Link
              to="/unibox"
              className="rounded-3xl border border-slate-200/80 bg-white p-5 shadow-[0_1px_3px_rgba(6,32,86,0.04)] hover:border-[#062056]/40 transition flex flex-col justify-between gap-4 !no-underline"
            >
              <div className="flex items-center justify-between">
                <span className="text-xs font-bold text-slate-500">Human Replies ({rangeDays}d)</span>
                <span className="w-8 h-8 rounded-xl bg-emerald-50 text-emerald-700 flex items-center justify-center">
                  <RiMailCheckLine size={16} />
                </span>
              </div>
              <div className="space-y-2">
                <div className="flex items-baseline justify-between gap-2">
                  <span className="text-3xl font-extrabold text-[#062056] tabular-nums">
                    {kpis.replies.toLocaleString()}
                  </span>
                  <span className="px-2 py-0.5 rounded-full bg-sky-50 text-sky-700 text-[11px] font-bold border border-sky-200/70">
                    {kpis.sent > 0 ? `${kpis.replyRate.toFixed(1)}% rate` : 'Unique'}
                  </span>
                </div>
                <MiniBars values={kpis.replySeries} color="#4EA600" />
              </div>
            </Link>

            {/* Contacts & Renewals */}
            <Link
              to="/leads"
              className="rounded-3xl border border-slate-200/80 bg-white p-5 shadow-[0_1px_3px_rgba(6,32,86,0.04)] hover:border-[#062056]/40 transition flex flex-col justify-between gap-4 !no-underline"
            >
              <div className="flex items-center justify-between">
                <span className="text-xs font-bold text-slate-500">Total Contacts</span>
                <span className="w-8 h-8 rounded-xl bg-indigo-50 text-indigo-700 flex items-center justify-center">
                  <RiContactsLine size={16} />
                </span>
              </div>
              <div className="space-y-2.5">
                <div className="text-3xl font-extrabold text-[#062056] tabular-nums">
                  {Number(summary.total_clients ?? 0).toLocaleString()}
                </div>
                <div className="flex flex-wrap items-center gap-1.5 text-[11px] font-semibold">
                  <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-amber-50 text-amber-700 border border-amber-200/70">
                    <RiUserHeartLine size={12} /> {summary.due_followups ?? 0} follow-ups
                  </span>
                  <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-violet-50 text-violet-700 border border-violet-200/70">
                    <RiTimerFlashLine size={12} /> {summary.upcoming_renewals_7d ?? 0} due 7d
                  </span>
                </div>
              </div>
            </Link>
          </div>
        </div>

        {/* Middle Row: Performance Chart + Active Automations */}
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
          {/* Campaign Performance Chart */}
          <div className="lg:col-span-8 rounded-3xl border border-slate-200/80 bg-white p-5 shadow-[0_1px_3px_rgba(6,32,86,0.04)] flex flex-col">
            <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 mb-4">
              <div>
                <h2 className="text-base font-extrabold text-[#062056]">Campaign Performance</h2>
                <p className="text-xs text-slate-500">
                  Real daily sends, tracked unique opens &amp; genuine human replies (last {rangeDays} days).
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-3 text-[11px] font-bold text-slate-600">
                <span className="inline-flex items-center gap-1.5">
                  <span className="w-2.5 h-2.5 rounded-full bg-[#062056]" /> Sent
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span className="w-2.5 h-2.5 rounded-full bg-[#3B82F6]" /> Unique Opens
                </span>
                <span className="inline-flex items-center gap-1.5">
                  <span className="w-2.5 h-2.5 rounded-full bg-[#4EA600]" /> Replies
                </span>
              </div>
            </div>

            {hasChartActivity ? (
              <div className="h-64 w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <AreaChart data={chartData} margin={{ top: 8, right: 12, left: -18, bottom: 0 }}>
                    <defs>
                      <linearGradient id="sgSentFill" x1="0" y1="0" x2="0" y2="1">
                        <stop offset="5%" stopColor="#062056" stopOpacity={0.2} />
                        <stop offset="95%" stopColor="#062056" stopOpacity={0.01} />
                      </linearGradient>
                      <linearGradient id="sgOpenFill" x1="0" y1="0" x2="0" y2="1">
                        <stop offset="5%" stopColor="#3B82F6" stopOpacity={0.18} />
                        <stop offset="95%" stopColor="#3B82F6" stopOpacity={0.01} />
                      </linearGradient>
                      <linearGradient id="sgReplyFill" x1="0" y1="0" x2="0" y2="1">
                        <stop offset="5%" stopColor="#4EA600" stopOpacity={0.22} />
                        <stop offset="95%" stopColor="#4EA600" stopOpacity={0.01} />
                      </linearGradient>
                    </defs>
                    <CartesianGrid strokeDasharray="3 3" stroke="#E2E8F0" vertical={false} />
                    <XAxis
                      dataKey="label"
                      tick={{ fontSize: 11, fill: '#64748B' }}
                      axisLine={false}
                      tickLine={false}
                      minTickGap={20}
                    />
                    <YAxis
                      tick={{ fontSize: 11, fill: '#64748B' }}
                      axisLine={false}
                      tickLine={false}
                      allowDecimals={false}
                    />
                    <Tooltip content={<ChartTooltip />} />
                    <Area
                      type="monotone"
                      dataKey="sent"
                      name="Sent"
                      stroke="#062056"
                      strokeWidth={2.2}
                      fill="url(#sgSentFill)"
                    />
                    <Area
                      type="monotone"
                      dataKey="opens"
                      name="Unique Opens"
                      stroke="#3B82F6"
                      strokeWidth={2}
                      fill="url(#sgOpenFill)"
                    />
                    <Area
                      type="monotone"
                      dataKey="replies"
                      name="Replies"
                      stroke="#4EA600"
                      strokeWidth={2}
                      fill="url(#sgReplyFill)"
                    />
                  </AreaChart>
                </ResponsiveContainer>
              </div>
            ) : (
              <div className="h-64 rounded-2xl border border-dashed border-slate-200 bg-[#F8FAFC] flex flex-col items-center justify-center text-center px-6 gap-2">
                <RiBarChartBoxLine size={32} className="text-slate-300" />
                <div className="text-sm font-bold text-slate-700">No sending activity in the last {rangeDays} days</div>
                <p className="text-xs text-slate-500 max-w-sm">
                  Once an approved campaign sends emails, your real daily delivery, open, and human reply trends appear here.
                </p>
                <Link
                  to="/campaigns"
                  className="mt-1 inline-flex items-center gap-1 text-xs font-bold text-[#062056] hover:underline"
                >
                  Open Campaigns <RiArrowRightLine size={13} />
                </Link>
              </div>
            )}
          </div>

          {/* Active Automations */}
          <div className="lg:col-span-4 rounded-3xl border border-slate-200/80 bg-white p-5 shadow-[0_1px_3px_rgba(6,32,86,0.04)] flex flex-col justify-between gap-4">
            <div className="space-y-3">
              <div className="flex items-center justify-between">
                <div>
                  <h2 className="text-base font-extrabold text-[#062056]">Active Automations</h2>
                  <p className="text-xs text-slate-500">Greetings &amp; payment rules.</p>
                </div>
                <span className="text-xs font-bold px-2.5 py-1 rounded-full bg-indigo-50 text-indigo-700 border border-indigo-200/70">
                  {activeAutos.length} live
                </span>
              </div>

              {activeAutos.length === 0 ? (
                <div className="rounded-2xl bg-[#F8FAFC] border border-dashed border-slate-200 p-5 text-center space-y-1.5">
                  <RiGlobalLine size={24} className="mx-auto text-slate-300" />
                  <div className="text-xs font-bold text-slate-700">No automations live yet</div>
                  <p className="text-[11px] text-slate-500">
                    Launch country-wise festival greetings or scheduled payment follow-up rules in one click.
                  </p>
                </div>
              ) : (
                <div className="space-y-2.5">
                  {activeAutos.slice(0, 4).map((a) => (
                    <div key={a.id} className="p-3 rounded-2xl bg-[#F8FAFC] border border-slate-200/70 flex items-center justify-between gap-2">
                      <div className="min-w-0">
                        <div className="text-xs font-bold text-[#062056] truncate">{a.name}</div>
                        <div className="text-[11px] text-slate-500 mt-0.5 truncate">
                          {a.country_filter ? `Region: ${a.country_filter}` : 'All countries'}
                        </div>
                      </div>
                      <span
                        className={`shrink-0 px-2 py-0.5 rounded-full text-[10px] font-bold border ${
                          a.campaign_authorized
                            ? 'bg-emerald-50 text-emerald-700 border-emerald-200'
                            : 'bg-amber-50 text-amber-700 border-amber-200'
                        }`}
                      >
                        {a.campaign_authorized ? 'Ready' : 'Approval'}
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </div>

            <Link
              to="/automations"
              className="block w-full text-center py-2.5 rounded-2xl bg-[#062056] text-white text-xs font-bold hover:bg-[#0B2F70] transition !no-underline"
            >
              Manage Automations
            </Link>
          </div>
        </div>

        {/* Bottom Row: Email Health Gauge + Campaigns & Today's Queue */}
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start">
          {/* Deliverability & Email Health Card */}
          <div className="lg:col-span-4 space-y-5">
            <div className="rounded-3xl border border-slate-200/80 bg-white p-5 shadow-[0_1px_3px_rgba(6,32,86,0.04)] space-y-3">
              <div className="flex items-center justify-between">
                <div>
                  <h2 className="text-base font-extrabold text-[#062056]">Email Health</h2>
                  <p className="text-xs text-slate-500">Based on real list &amp; inbox evidence.</p>
                </div>
                <RiShieldCheckLine size={20} className="text-[#4EA600]" />
              </div>

              <HealthGauge score={primaryScore?.score} status={primaryScore?.status} />

              {/* Eligibility Stacked Bar */}
              <div className="space-y-1.5">
                <div className="flex items-center justify-between text-[11px] font-semibold text-slate-500">
                  <span>Validated Recipients</span>
                  <span className="text-[#062056] font-bold">{rcTotal}</span>
                </div>
                <div className="h-2.5 rounded-full bg-slate-100 overflow-hidden flex">
                  {rcTotal > 0 ? (
                    <>
                      <div className="bg-emerald-500" style={{ width: `${rcPct(rc.eligible)}%` }} title={`Eligible: ${rc.eligible || 0}`} />
                      <div className="bg-amber-400" style={{ width: `${rcPct(rc.risky)}%` }} title={`Risky: ${rc.risky || 0}`} />
                      <div className="bg-rose-500" style={{ width: `${rcPct(rc.blocked)}%` }} title={`Blocked: ${rc.blocked || 0}`} />
                      <div className="bg-slate-300" style={{ width: `${rcPct(rc.unknown)}%` }} title={`Unknown: ${rc.unknown || 0}`} />
                    </>
                  ) : (
                    <div className="bg-slate-200 w-full" />
                  )}
                </div>
                <div className="grid grid-cols-2 gap-x-3 gap-y-1 pt-1 text-[11px]">
                  <div className="flex items-center justify-between text-slate-600">
                    <span className="flex items-center gap-1.5"><span className="w-2 h-2 rounded-full bg-emerald-500" />Eligible</span>
                    <span className="font-bold text-slate-800">{rc.eligible ?? 0}</span>
                  </div>
                  <div className="flex items-center justify-between text-slate-600">
                    <span className="flex items-center gap-1.5"><span className="w-2 h-2 rounded-full bg-amber-400" />Risky</span>
                    <span className="font-bold text-slate-800">{rc.risky ?? 0}</span>
                  </div>
                  <div className="flex items-center justify-between text-slate-600">
                    <span className="flex items-center gap-1.5"><span className="w-2 h-2 rounded-full bg-rose-500" />Blocked</span>
                    <span className="font-bold text-slate-800">{rc.blocked ?? 0}</span>
                  </div>
                  <div className="flex items-center justify-between text-slate-600">
                    <span className="flex items-center gap-1.5"><span className="w-2 h-2 rounded-full bg-slate-300" />Unknown</span>
                    <span className="font-bold text-slate-800">{rc.unknown ?? 0}</span>
                  </div>
                </div>
              </div>

              {/* Connected Inbox Health Summary */}
              <div className="pt-3 border-t border-slate-100 flex items-center justify-between text-xs">
                <span className="text-slate-500 font-medium">
                  Inboxes: <strong className="text-[#062056]">{inboxCounts.total ?? 0}</strong> connected
                </span>
                <div className="flex items-center gap-2 text-[11px] font-bold">
                  {(inboxCounts.healthy ?? 0) > 0 && <span className="text-emerald-700">{inboxCounts.healthy} ok</span>}
                  {(inboxCounts.warning ?? 0) > 0 && <span className="text-amber-700">{inboxCounts.warning} warn</span>}
                  {(inboxCounts.critical ?? 0) > 0 && <span className="text-rose-700">{inboxCounts.critical} issue</span>}
                </div>
              </div>

              <div className="flex items-center justify-between gap-2 pt-1">
                <span className="text-[11px] font-semibold text-emerald-700 bg-emerald-50 border border-emerald-200/70 rounded-full px-2.5 py-0.5">
                  Opt-out footer always on
                </span>
                <Link to="/email-health" className="text-xs font-bold text-[#062056] hover:underline">
                  Full Audit →
                </Link>
              </div>
            </div>

            {data?.festivals_soon?.length > 0 && (
              <div className="rounded-3xl border border-slate-200/80 bg-white p-5 shadow-[0_1px_3px_rgba(6,32,86,0.04)] space-y-3">
                <div className="flex items-center justify-between">
                  <h3 className="text-sm font-extrabold text-[#062056] flex items-center gap-1.5">
                    <RiGlobalLine size={16} className="text-indigo-600" />
                    Upcoming Festivals
                  </h3>
                  <Link to="/automations" className="text-xs font-semibold text-indigo-600 hover:underline">
                    Schedule →
                  </Link>
                </div>
                <div className="divide-y divide-slate-100">
                  {data.festivals_soon.map((f) => (
                    <div key={f.key} className="flex items-center justify-between text-xs py-2.5">
                      <div>
                        <div className="font-bold text-slate-800">{f.label}</div>
                        <div className="text-[11px] text-slate-400">{f.default_date}</div>
                      </div>
                      <span className="px-2.5 py-0.5 rounded-full bg-slate-100 text-slate-700 font-bold text-[11px]">
                        {f.days_away === 0 ? 'Today' : `${f.days_away}d`}
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>

          {/* Right Main: Recent Campaigns + Today's Queue */}
          <div className="lg:col-span-8 space-y-5">
            {/* Recent Campaigns Strip */}
            <div className="rounded-3xl border border-slate-200/80 bg-white shadow-[0_1px_3px_rgba(6,32,86,0.04)] overflow-hidden">
              <div className="px-5 py-4 border-b border-slate-100 flex items-center justify-between">
                <div>
                  <h2 className="text-base font-extrabold text-[#062056]">Recent Campaigns ({campaignTotal})</h2>
                  <p className="text-xs text-slate-500">Every campaign stays in draft until you explicitly approve it.</p>
                </div>
                <Link to="/campaigns" className="text-xs font-bold text-[#062056] hover:underline shrink-0">
                  View All →
                </Link>
              </div>
              {campaigns.length === 0 ? (
                <div className="p-6 text-center text-xs text-slate-500">
                  No campaigns created yet. Click <strong>New Campaign</strong> above to launch your first sequence.
                </div>
              ) : (
                <div className="divide-y divide-slate-100">
                  {campaigns.slice(0, 4).map((c) => {
                    const badge = campaignStatusBadge(c);
                    return (
                      <Link
                        key={c.id}
                        to={`/campaigns/${c.id}`}
                        className="px-5 py-3.5 flex items-center justify-between gap-3 hover:bg-slate-50/80 transition !no-underline"
                      >
                        <div className="min-w-0">
                          <div className="text-sm font-bold text-[#062056] truncate">{c.name}</div>
                          <div className="text-[11px] text-slate-500 mt-0.5 flex flex-wrap items-center gap-x-3">
                            <span>{c.total_leads ?? c.lead_count ?? 0} contacts</span>
                            <span>{c.sent_count ?? 0} sent</span>
                            <span>{c.reply_count ?? 0} replies</span>
                          </div>
                        </div>
                        <div className="flex items-center gap-2 shrink-0">
                          <span className={`px-2.5 py-0.5 rounded-full text-[11px] font-bold ${badge.cls}`}>
                            {badge.label}
                          </span>
                          <RiArrowRightLine size={15} className="text-slate-400" />
                        </div>
                      </Link>
                    );
                  })}
                </div>
              )}
            </div>

            {/* Today's Action Queue */}
            <div className="rounded-3xl border border-slate-200/80 bg-white shadow-[0_1px_3px_rgba(6,32,86,0.04)] overflow-hidden">
              <div className="p-5 border-b border-slate-100 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                <div>
                  <h2 className="text-base font-extrabold text-[#062056]">Today&apos;s Queue ({items.length})</h2>
                  <p className="text-xs text-slate-500">Follow-ups, renewals, checklists &amp; celebrations due soon.</p>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {QUEUE_FILTERS.map((f) => (
                    <button
                      key={f.key}
                      type="button"
                      onClick={() => setFilter(f.key)}
                      className={`px-3 py-1 rounded-full text-[11px] font-bold border transition ${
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
                <div className="p-8 text-center text-sm text-slate-500">Loading workspace…</div>
              ) : items.length === 0 ? (
                <div className="p-8 text-center space-y-2">
                  <RiCheckboxCircleLine className="mx-auto text-emerald-500" size={32} />
                  <div className="text-sm font-bold text-slate-800">
                    {summary.total_clients === 0
                      ? 'Ready for your first contacts'
                      : 'All caught up for the next 7 days'}
                  </div>
                  <p className="text-xs text-slate-500 max-w-md mx-auto">
                    {summary.total_clients === 0
                      ? 'Import a CSV in Contacts & Leads or add renewal/follow-up dates on any contact.'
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
                            <span className={`px-2 py-0.5 rounded-full text-[10px] font-bold ${badge.cls}`}>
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
                          <Link
                            to={item.link}
                            className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl border border-slate-200 bg-white text-xs font-bold text-[#062056] hover:bg-slate-100 !no-underline"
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
          </div>
        </div>
      </div>
    </div>
  );
}
