import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  ResponsiveContainer,
  BarChart,
  Bar,
  LineChart,
  Line,
  AreaChart,
  Area,
  XAxis,
  YAxis,
  Tooltip,
  CartesianGrid,
  Legend,
} from 'recharts';
import {
  RiShieldCheckLine,
  RiAlertLine,
  RiCloseCircleLine,
  RiQuestionLine,
  RiInformationLine,
  RiRefreshLine,
  RiUpload2Line,
  RiDownload2Line,
  RiMailCheckLine,
  RiMailCloseLine,
  RiCloseLine,
  RiSearchLine,
  RiEyeLine,
} from 'react-icons/ri';
import { api } from '../api';

const STATUS_META = {
  HEALTHY: {
    label: 'Healthy',
    cls: 'bg-emerald-100 text-emerald-800 border-emerald-200',
    icon: RiShieldCheckLine,
  },
  WARNING: {
    label: 'Needs attention',
    cls: 'bg-amber-100 text-amber-800 border-amber-200',
    icon: RiAlertLine,
  },
  CRITICAL: {
    label: 'Critical',
    cls: 'bg-rose-100 text-rose-800 border-rose-200',
    icon: RiCloseCircleLine,
  },
  DISCONNECTED: {
    label: 'Disconnected',
    cls: 'bg-rose-100 text-rose-800 border-rose-200',
    icon: RiMailCloseLine,
  },
  UNKNOWN: {
    label: 'Unknown',
    cls: 'bg-slate-100 text-slate-700 border-slate-200',
    icon: RiQuestionLine,
  },
  PASS: {
    label: 'Pass',
    cls: 'bg-emerald-100 text-emerald-800 border-emerald-200',
    icon: RiShieldCheckLine,
  },
  MISSING: {
    label: 'Missing',
    cls: 'bg-rose-100 text-rose-800 border-rose-200',
    icon: RiCloseCircleLine,
  },
  INFO: {
    label: 'Info',
    cls: 'bg-sky-100 text-sky-800 border-sky-200',
    icon: RiInformationLine,
  },
  eligible: {
    label: 'Eligible',
    cls: 'bg-emerald-100 text-emerald-800 border-emerald-200',
    icon: RiShieldCheckLine,
  },
  risky: {
    label: 'Risky',
    cls: 'bg-amber-100 text-amber-800 border-amber-200',
    icon: RiAlertLine,
  },
  blocked: {
    label: 'Blocked',
    cls: 'bg-rose-100 text-rose-800 border-rose-200',
    icon: RiCloseCircleLine,
  },
  unknown: {
    label: 'Unknown',
    cls: 'bg-slate-100 text-slate-700 border-slate-200',
    icon: RiQuestionLine,
  },
};

function StatusBadge({ status, text }) {
  const meta = STATUS_META[status] || STATUS_META.UNKNOWN;
  const Icon = meta.icon;
  return (
    <span className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full border text-[11px] font-semibold whitespace-nowrap ${meta.cls}`}>
      <Icon size={12} className="shrink-0" />
      <span>{text || meta.label}</span>
    </span>
  );
}

function EmptyChart({ message }) {
  return (
    <div className="h-56 flex flex-col items-center justify-center text-center px-4 text-xs text-slate-500 border border-dashed border-slate-200 rounded-xl bg-slate-50/50">
      <RiInformationLine size={20} className="text-slate-400 mb-1.5" />
      <p>{message}</p>
    </div>
  );
}

function ScoreCard({ title, data }) {
  const score = data?.score;
  const status = data?.status || 'UNKNOWN';
  return (
    <div className="bg-white rounded-xl border border-slate-200 p-4 sm:p-5 shadow-sm flex flex-col gap-3 min-w-0">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="text-xs font-semibold uppercase tracking-wide text-slate-500">{title}</div>
          <div className="text-3xl font-extrabold text-slate-900 tabular-nums mt-1">
            {score === null || score === undefined ? '—' : `${score}/100`}
          </div>
        </div>
        <StatusBadge status={status} text={data?.label} />
      </div>
      <ul className="space-y-1 text-xs text-slate-600">
        {(data?.factors || []).map((f, i) => (
          <li key={i} className="leading-snug">• {f}</li>
        ))}
      </ul>
      {data?.note && <p className="text-[11px] text-slate-400 pt-2 border-t border-slate-100">{data.note}</p>}
    </div>
  );
}

function ChartCard({ title, subtitle, children }) {
  return (
    <div className="bg-white rounded-xl border border-slate-200 p-4 sm:p-5 shadow-sm space-y-3 min-w-0">
      <div>
        <h3 className="text-sm font-semibold text-slate-900">{title}</h3>
        {subtitle && <p className="text-xs text-slate-500 mt-0.5">{subtitle}</p>}
      </div>
      {children}
    </div>
  );
}

const VALIDATION_STATUS_OPTIONS = [
  'VALID_SYNTAX',
  'DOMAIN_VALID',
  'MX_VALID',
  'PUBLISHED',
  'VERIFIED_WITH_EVIDENCE',
  'CATCH_ALL',
  'ROLE_BASED',
  'DISPOSABLE',
  'INVALID',
  'HARD_BOUNCED',
  'SOFT_BOUNCED',
  'SUPPRESSED',
  'UNSUBSCRIBED',
  'UNKNOWN',
  'TEMPORARY_CHECK_FAILURE',
];

export default function EmailHealth() {
  const [activeTab, setActiveTab] = useState('overview');
  const [filters, setFilters] = useState({
    days: 30,
    campaign_id: '',
    inbox_id: '',
    domain: '',
    status: '',
  });
  const [overview, setOverview] = useState(null);
  const [campaigns, setCampaigns] = useState([]);
  const [recipients, setRecipients] = useState({ total: 0, items: [] });
  const [recFilters, setRecFilters] = useState({ q: '', eligibility: '', status: '' });

  const [quickEmailsText, setQuickEmailsText] = useState('');
  const [quickResults, setQuickResults] = useState(null);
  const [csvFile, setCsvFile] = useState(null);
  const [csvPreview, setCsvPreview] = useState(null);
  const [csvBusy, setCsvBusy] = useState(false);

  const [selectedInboxId, setSelectedInboxId] = useState(null);
  const [inboxDetail, setInboxDetail] = useState(null);
  const [checkingDomainId, setCheckingDomainId] = useState(null);

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const loadOverview = useCallback(async () => {
    setLoading(true);
    try {
      const params = new URLSearchParams({ days: String(filters.days) });
      if (filters.campaign_id) params.set('campaign_id', filters.campaign_id);
      if (filters.inbox_id) params.set('inbox_id', filters.inbox_id);
      if (filters.domain.trim()) params.set('domain', filters.domain.trim());
      if (filters.status) params.set('status', filters.status);

      const [ov, camps] = await Promise.all([
        api.get(`/email-health/overview?${params.toString()}`),
        api.get('/campaigns').catch(() => []),
      ]);
      setOverview(ov);
      setCampaigns(Array.isArray(camps) ? camps : camps?.items || []);
      setError('');
    } catch (err) {
      setError(err?.message || 'Failed to load Email Health data');
    } finally {
      setLoading(false);
    }
  }, [filters]);

  const loadRecipients = useCallback(async () => {
    try {
      const params = new URLSearchParams();
      if (recFilters.q.trim()) params.set('q', recFilters.q.trim());
      if (recFilters.eligibility) params.set('eligibility', recFilters.eligibility);
      if (recFilters.status) params.set('status', recFilters.status);
      const res = await api.get(`/email-health/recipients?${params.toString()}`);
      setRecipients(res || { total: 0, items: [] });
    } catch (err) {
      setError(err?.message || 'Failed to load recipient validation records');
    }
  }, [recFilters]);

  useEffect(() => {
    loadOverview();
  }, [loadOverview]);

  useEffect(() => {
    if (activeTab === 'recipients') {
      loadRecipients();
    }
  }, [activeTab, loadRecipients]);

  useEffect(() => {
    if (selectedInboxId === null) return undefined;
    const onKey = (e) => {
      if (e.key === 'Escape') {
        setSelectedInboxId(null);
        setInboxDetail(null);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [selectedInboxId]);

  const openInboxDetail = async (inboxId) => {
    setSelectedInboxId(inboxId);
    setInboxDetail(null);
    try {
      const res = await api.get(`/email-health/inboxes/${inboxId}?days=${filters.days}`);
      setInboxDetail(res);
    } catch (err) {
      setError(err?.message || 'Could not load inbox diagnostics');
    }
  };

  const handleRefreshDomain = async (inboxId) => {
    setCheckingDomainId(inboxId);
    try {
      await api.post(`/email-health/inboxes/${inboxId}/check-domain`, {});
      await loadOverview();
      if (selectedInboxId === inboxId) {
        await openInboxDetail(inboxId);
      }
    } catch (err) {
      setError(err?.message || 'Domain diagnostics refresh failed');
    } finally {
      setCheckingDomainId(null);
    }
  };

  const handleQuickValidate = async () => {
    const emails = quickEmailsText
      .split(/[\n,;]+/)
      .map((s) => s.trim())
      .filter(Boolean);
    if (!emails.length) return;
    try {
      const res = await api.post('/email-health/validate', { emails, persist: true });
      setQuickResults(res?.results || []);
      await loadRecipients();
    } catch (err) {
      setError(err?.message || 'Validation failed');
    }
  };

  const handleCsvPreview = async () => {
    if (!csvFile) return;
    setCsvBusy(true);
    setError('');
    try {
      const fd = new FormData();
      fd.append('file', csvFile);
      const res = await fetch('/api/email-health/csv/preview', {
        method: 'POST',
        credentials: 'include',
        body: fd,
      });
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        throw new Error(body.detail || `CSV preview failed (${res.status})`);
      }
      setCsvPreview(await res.json());
    } catch (err) {
      setError(err?.message || 'CSV validation failed');
    } finally {
      setCsvBusy(false);
    }
  };

  const handleDownloadCsvReport = async () => {
    if (!csvFile) return;
    setCsvBusy(true);
    try {
      const fd = new FormData();
      fd.append('file', csvFile);
      const res = await fetch('/api/email-health/csv/report', {
        method: 'POST',
        credentials: 'include',
        body: fd,
      });
      if (!res.ok) throw new Error(`Report download failed (${res.status})`);
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = 'sellgym-email-health-report.csv';
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch (err) {
      setError(err?.message || 'Could not download report');
    } finally {
      setCsvBusy(false);
    }
  };

  const rc = overview?.recipient_counts || {};
  const ic = overview?.inbox_counts || {};
  const charts = overview?.charts || {};
  const openStats = overview?.open_tracking || {};
  const recs = overview?.recommendations || [];
  const inboxes = overview?.inboxes || [];
  const matrix = overview?.campaign_inbox_matrix || [];

  return (
    <div className="min-h-0 flex-1 overflow-y-auto overflow-x-hidden w-full">
      <div className="max-w-7xl mx-auto p-4 sm:p-6 lg:p-8 pb-24 sm:pb-12 space-y-6">
        {/* Hero */}
        <div className="rounded-2xl bg-gradient-to-r from-[#062056] via-[#0B2F70] to-[#0A2558] text-white p-5 sm:p-6 shadow-sm">
          <div className="flex flex-col xl:flex-row xl:items-center xl:justify-between gap-4">
            <div className="min-w-0">
              <div className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-white/15 text-[#84F500] text-xs font-semibold mb-2">
                <RiShieldCheckLine size={14} />
                <span>
                  {overview?.config?.pre_send_enforcement_enabled
                    ? 'PRE-SEND ENFORCEMENT ACTIVE'
                    : 'READ-ONLY AUDIT + COMPLIANCE GATE'}
                </span>
              </div>
              <h1 className="text-2xl sm:text-3xl font-bold tracking-tight">Email Health Intelligence</h1>
              <p className="text-slate-200 text-xs sm:text-sm mt-1.5 max-w-2xl leading-relaxed">
                Verify recipient safety, diagnose connected sender inboxes &amp; SPF/DKIM/DMARC records, pinpoint delivery failures by inbox, and protect campaigns using real database evidence. Never promises 100% deliverability.
              </p>
            </div>
            <div className="grid grid-cols-2 sm:flex sm:flex-wrap gap-2 shrink-0">
              {[
                ['overview', 'Overview & Graphs'],
                ['inboxes', `Sender Inboxes (${inboxes.length})`],
                ['recipients', 'Recipients & CSV'],
                ['recommendations', `Recommendations (${recs.length})`],
              ].map(([id, label]) => (
                <button
                  key={id}
                  type="button"
                  onClick={() => setActiveTab(id)}
                  className={`px-3.5 py-2 rounded-xl text-xs sm:text-sm font-semibold transition whitespace-nowrap ${
                    activeTab === id
                      ? 'bg-[#84F500] text-[#062056]'
                      : 'bg-white/10 text-slate-100 hover:bg-white/20'
                  }`}
                >
                  {label}
                </button>
              ))}
              <Link
                to="/domain-check"
                className="px-3.5 py-2 rounded-xl text-xs sm:text-sm font-semibold transition whitespace-nowrap bg-white/15 border border-[#84F500]/40 text-[#84F500] hover:bg-white/25 inline-flex items-center justify-center gap-1.5"
              >
                <RiShieldCheckLine size={15} />
                Domain Check &amp; Badge
              </Link>
            </div>
          </div>
        </div>

        {/* Filter bar */}
        <div className="bg-white rounded-xl border border-slate-200 p-4 shadow-sm grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-6 gap-3 items-end">
          <div>
            <label className="block text-[11px] font-semibold text-slate-600 mb-1">Date Range</label>
            <select
              value={filters.days}
              onChange={(e) => setFilters({ ...filters, days: Number(e.target.value) })}
              className="w-full px-3 py-2 rounded-lg border border-slate-300 text-xs sm:text-sm"
            >
              <option value={7}>Last 7 days</option>
              <option value={30}>Last 30 days</option>
              <option value={90}>Last 90 days</option>
              <option value={365}>Last 365 days</option>
            </select>
          </div>
          <div>
            <label className="block text-[11px] font-semibold text-slate-600 mb-1">Campaign</label>
            <select
              value={filters.campaign_id}
              onChange={(e) => setFilters({ ...filters, campaign_id: e.target.value })}
              className="w-full px-3 py-2 rounded-lg border border-slate-300 text-xs sm:text-sm"
            >
              <option value="">All Campaigns</option>
              {campaigns.map((c) => (
                <option key={c.id} value={c.id}>{c.name}</option>
              ))}
            </select>
          </div>
          <div>
            <label className="block text-[11px] font-semibold text-slate-600 mb-1">Sender Inbox</label>
            <select
              value={filters.inbox_id}
              onChange={(e) => setFilters({ ...filters, inbox_id: e.target.value })}
              className="w-full px-3 py-2 rounded-lg border border-slate-300 text-xs sm:text-sm"
            >
              <option value="">All Inboxes</option>
              {inboxes.map((i) => (
                <option key={i.id} value={i.id}>{i.email}</option>
              ))}
            </select>
          </div>
          <div>
            <label className="block text-[11px] font-semibold text-slate-600 mb-1">Recipient Domain</label>
            <input
              type="text"
              placeholder="e.g. acme.com"
              value={filters.domain}
              onChange={(e) => setFilters({ ...filters, domain: e.target.value })}
              className="w-full px-3 py-2 rounded-lg border border-slate-300 text-xs sm:text-sm"
            />
          </div>
          <div>
            <label className="block text-[11px] font-semibold text-slate-600 mb-1">Validation Status</label>
            <select
              value={filters.status}
              onChange={(e) => setFilters({ ...filters, status: e.target.value })}
              className="w-full px-3 py-2 rounded-lg border border-slate-300 text-xs sm:text-sm"
            >
              <option value="">All Statuses</option>
              {VALIDATION_STATUS_OPTIONS.map((st) => (
                <option key={st} value={st}>{st}</option>
              ))}
            </select>
          </div>
          <button
            type="button"
            onClick={loadOverview}
            disabled={loading}
            className="inline-flex items-center justify-center gap-1.5 px-4 py-2 rounded-lg bg-[#062056] hover:bg-[#0B2F70] text-white text-xs sm:text-sm font-semibold disabled:opacity-60"
          >
            <RiRefreshLine size={15} /> Refresh
          </button>
        </div>

        {error && (
          <div className="flex items-start justify-between gap-3 px-4 py-3 rounded-xl bg-rose-50 border border-rose-200 text-rose-800 text-sm">
            <span>{error}</span>
            <button type="button" onClick={() => setError('')} className="p-0.5"><RiCloseLine size={16} /></button>
          </div>
        )}

        {/* TAB 1: OVERVIEW & 8 GRAPHS */}
        {activeTab === 'overview' && (
          <div className="space-y-6">
            {/* Deterministic Score Cards */}
            <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
              <ScoreCard title="Recipient List Health" data={overview?.scores?.recipient_list} />
              <ScoreCard title="Sender Inbox Health" data={overview?.scores?.sender_inboxes} />
              <ScoreCard title="Campaign Health" data={overview?.scores?.campaign_health} />
            </div>

            {/* 12 Overview KPIs */}
            <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3">
              {[
                ['Validated Recipients', rc.total ?? 0, 'UNKNOWN', `${rc.total_contacts_in_db ?? 0} total contacts`],
                ['Eligible', rc.eligible ?? 0, 'HEALTHY', 'Passed validation checks'],
                ['Risky', rc.risky ?? 0, 'WARNING', 'Catch-all / role / soft bounce'],
                ['Blocked', rc.blocked ?? 0, 'CRITICAL', 'Invalid / suppressed / unsub'],
                ['Unknown', rc.unknown ?? 0, 'UNKNOWN', 'Insufficient evidence'],
                ['Hard-Bounced', rc.hard_bounced ?? 0, rc.hard_bounced ? 'CRITICAL' : 'HEALTHY', 'Permanent bounce history'],
                ['Unsubscribed', rc.unsubscribed ?? 0, 'INFO', 'Global / campaign opt-outs'],
                ['Duplicates', rc.duplicates ?? 0, rc.duplicates ? 'WARNING' : 'HEALTHY', 'Duplicate lead emails'],
                ['Connected Inboxes', ic.total ?? 0, 'INFO', 'Active non-deleted inboxes'],
                ['Healthy Inboxes', ic.healthy ?? 0, 'HEALTHY', 'No critical errors'],
                ['Attention Needed', ic.warning ?? 0, ic.warning ? 'WARNING' : 'HEALTHY', 'Warnings or DNS gaps'],
                ['Critical Inboxes', ic.critical ?? 0, ic.critical ? 'CRITICAL' : 'HEALTHY', 'Auth / failure threshold'],
              ].map(([label, val, st, sub]) => (
                <div key={label} className="bg-white rounded-xl border border-slate-200 p-3.5 shadow-sm min-w-0">
                  <div className="text-[11px] font-semibold text-slate-500 truncate">{label}</div>
                  <div className="text-2xl font-bold text-slate-900 tabular-nums mt-1">{val}</div>
                  <div className="mt-1.5 flex items-center justify-between gap-1">
                    <StatusBadge status={st} text={sub.split(' ')[0]} />
                  </div>
                  <div className="text-[10px] text-slate-400 mt-1 truncate" title={sub}>{sub}</div>
                </div>
              ))}
            </div>

            {/* 8 Real-Data Graphs */}
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
              <ChartCard title="1. Recipient Health Distribution" subtitle="Actual validation records grouped by canonical status">
                {(charts.recipient_distribution || []).length === 0 ? (
                  <EmptyChart message="No validated recipient records yet. Audit a campaign or validate a CSV." />
                ) : (
                  <div className="h-56">
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart data={charts.recipient_distribution}>
                        <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                        <XAxis dataKey="status" tick={{ fontSize: 10 }} interval={0} angle={-20} textAnchor="end" height={52} />
                        <YAxis allowDecimals={false} tick={{ fontSize: 11 }} />
                        <Tooltip />
                        <Bar dataKey="count" fill="#0B2F70" radius={[4, 4, 0, 0]} />
                      </BarChart>
                    </ResponsiveContainer>
                  </div>
                )}
              </ChartCard>

              <ChartCard title="2. Delivery Success & Failure Trends" subtitle="API-accepted sends vs recorded failures">
                {(charts.delivery_trends || []).length === 0 ? (
                  <EmptyChart message="No sending activity recorded in the selected date window." />
                ) : (
                  <div className="h-56">
                    <ResponsiveContainer width="100%" height="100%">
                      <AreaChart data={charts.delivery_trends}>
                        <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                        <XAxis dataKey="date" tick={{ fontSize: 10 }} />
                        <YAxis allowDecimals={false} tick={{ fontSize: 11 }} />
                        <Tooltip />
                        <Legend />
                        <Area type="monotone" dataKey="sent" name="API Accepted" stroke="#10b981" fill="#10b98133" />
                        <Area type="monotone" dataKey="failures" name="Failures" stroke="#ef4444" fill="#ef444433" />
                      </AreaChart>
                    </ResponsiveContainer>
                  </div>
                )}
              </ChartCard>

              <ChartCard title="3. Bounce-Rate History (%)" subtitle="Observed permanent bounces divided by sent messages per day">
                {(charts.bounce_rate_history || []).length === 0 ? (
                  <EmptyChart message="No bounce-rate history available yet." />
                ) : (
                  <div className="h-56">
                    <ResponsiveContainer width="100%" height="100%">
                      <LineChart data={charts.bounce_rate_history}>
                        <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                        <XAxis dataKey="date" tick={{ fontSize: 10 }} />
                        <YAxis tick={{ fontSize: 11 }} unit="%" />
                        <Tooltip />
                        <Line type="monotone" dataKey="bounce_rate_pct" name="Bounce Rate %" stroke="#e11d48" strokeWidth={2} />
                      </LineChart>
                    </ResponsiveContainer>
                  </div>
                )}
              </ChartCard>

              <ChartCard title="4. Sender Inbox Performance Comparison" subtitle="Sends vs failures across connected inboxes">
                {(charts.inbox_performance || []).length === 0 ? (
                  <EmptyChart message="No connected sender inboxes with activity found." />
                ) : (
                  <div className="h-56">
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart data={charts.inbox_performance}>
                        <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                        <XAxis dataKey="email" tick={{ fontSize: 10 }} />
                        <YAxis allowDecimals={false} tick={{ fontSize: 11 }} />
                        <Tooltip />
                        <Legend />
                        <Bar dataKey="sent" name="Sent" fill="#0ea5e9" radius={[4, 4, 0, 0]} />
                        <Bar dataKey="failures" name="Failures" fill="#ef4444" radius={[4, 4, 0, 0]} />
                      </BarChart>
                    </ResponsiveContainer>
                  </div>
                )}
              </ChartCard>

              <ChartCard title="5. Campaign-Wise Email Health" subtitle="Sent messages, bounces, and genuine human replies">
                {(charts.campaign_health || []).length === 0 ? (
                  <EmptyChart message="No campaigns found." />
                ) : (
                  <div className="h-56">
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart data={charts.campaign_health}>
                        <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                        <XAxis dataKey="campaign_name" tick={{ fontSize: 10 }} />
                        <YAxis allowDecimals={false} tick={{ fontSize: 11 }} />
                        <Tooltip />
                        <Legend />
                        <Bar dataKey="sent" name="Sent" fill="#062056" />
                        <Bar dataKey="human_replies" name="Human Replies" fill="#10b981" />
                        <Bar dataKey="hard_bounced" name="Bounced" fill="#f43f5e" />
                      </BarChart>
                    </ResponsiveContainer>
                  </div>
                )}
              </ChartCard>

              <ChartCard title="6. Daily Sending Activity" subtitle="Daily outbound submission volume">
                {(charts.daily_sending_activity || []).length === 0 ? (
                  <EmptyChart message="No daily sending logs yet." />
                ) : (
                  <div className="h-56">
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart data={charts.daily_sending_activity}>
                        <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                        <XAxis dataKey="date" tick={{ fontSize: 10 }} />
                        <YAxis allowDecimals={false} tick={{ fontSize: 11 }} />
                        <Tooltip />
                        <Bar dataKey="sent" name="Emails Sent" fill="#6366f1" radius={[4, 4, 0, 0]} />
                      </BarChart>
                    </ResponsiveContainer>
                  </div>
                )}
              </ChartCard>

              <ChartCard title="7. Failure Reason Distribution" subtitle="Classified permanent, temporary, quota, and auth errors">
                {(charts.failure_reasons || []).length === 0 ? (
                  <EmptyChart message="No classified delivery failures recorded in this period." />
                ) : (
                  <div className="h-56">
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart data={charts.failure_reasons} layout="vertical">
                        <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                        <XAxis type="number" allowDecimals={false} tick={{ fontSize: 11 }} />
                        <YAxis type="category" dataKey="reason" tick={{ fontSize: 10 }} width={120} />
                        <Tooltip />
                        <Bar dataKey="count" name="Count" fill="#f59e0b" radius={[0, 4, 4, 0]} />
                      </BarChart>
                    </ResponsiveContainer>
                  </div>
                )}
              </ChartCard>

              <ChartCard title="8. Recipient Validation Trends" subtitle="Eligible, risky, blocked, and unknown validations over time">
                {(charts.validation_trends || []).length === 0 ? (
                  <EmptyChart message="No validation trend history yet. Run a campaign audit or CSV check." />
                ) : (
                  <div className="h-56">
                    <ResponsiveContainer width="100%" height="100%">
                      <AreaChart data={charts.validation_trends}>
                        <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                        <XAxis dataKey="date" tick={{ fontSize: 10 }} />
                        <YAxis allowDecimals={false} tick={{ fontSize: 11 }} />
                        <Tooltip />
                        <Legend />
                        <Area type="monotone" dataKey="eligible" stackId="1" stroke="#10b981" fill="#10b98155" />
                        <Area type="monotone" dataKey="risky" stackId="1" stroke="#f59e0b" fill="#f59e0b55" />
                        <Area type="monotone" dataKey="blocked" stackId="1" stroke="#ef4444" fill="#ef444455" />
                        <Area type="monotone" dataKey="unknown" stackId="1" stroke="#94a3b8" fill="#94a3b855" />
                      </AreaChart>
                    </ResponsiveContainer>
                  </div>
                )}
              </ChartCard>
            </div>

            {/* Open Tracking Accuracy Card */}
            <div className="bg-white rounded-xl border border-slate-200 p-5 shadow-sm space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <RiEyeLine className="text-[#062056]" size={18} />
                  <h3 className="text-sm font-semibold text-slate-900">Open Tracking Accuracy</h3>
                </div>
                <span className="text-[11px] text-slate-500">Transparent proxy &amp; bot separation</span>
              </div>
              <div className="grid grid-cols-2 sm:grid-cols-5 gap-3">
                {[
                  ['Raw Tracked Opens', openStats.raw_opens ?? 0],
                  ['Filtered (Human-Likely)', openStats.filtered_human_likely_opens ?? 0],
                  ['Suspected Bot / Proxy', openStats.suspected_automated_or_proxy ?? 0],
                  ['Unknown Agent', openStats.unknown_opens ?? 0],
                  ['Unique Tracked Opens', openStats.unique_tracked_opens ?? 0],
                ].map(([label, val]) => (
                  <div key={label} className="p-3 rounded-lg bg-slate-50 border border-slate-100">
                    <div className="text-xl font-bold text-slate-900 tabular-nums">{val}</div>
                    <div className="text-[11px] text-slate-500 mt-0.5">{label}</div>
                  </div>
                ))}
              </div>
              <p className="text-xs text-slate-500 leading-relaxed">{openStats.limitations}</p>
            </div>

            {/* Campaign-to-Inbox Performance Table */}
            <div className="bg-white rounded-xl border border-slate-200 p-5 shadow-sm space-y-3">
              <h3 className="text-sm font-semibold text-slate-900">Campaign-to-Inbox Performance Matrix</h3>
              {matrix.length === 0 ? (
                <p className="text-xs text-slate-500 py-4">No campaign sending records in the selected date window.</p>
              ) : (
                <div className="overflow-x-auto">
                  <table className="min-w-[640px] w-full text-sm">
                    <thead className="bg-slate-50 text-xs font-semibold text-slate-600">
                      <tr>
                        <th className="p-3">Campaign</th>
                        <th className="p-3">Sender Inbox</th>
                        <th className="p-3">Provider</th>
                        <th className="p-3 text-right">Sends</th>
                        <th className="p-3 text-right">Failures</th>
                        <th className="p-3 text-right">Fail Rate</th>
                        <th className="p-3">Health</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {matrix.map((row, idx) => (
                        <tr key={`${row.campaign_id}-${row.inbox_id}-${idx}`} className="hover:bg-slate-50">
                          <td className="p-3 font-medium">
                            <Link to={`/campaigns/${row.campaign_id}`} className="text-[#0B2F70] hover:underline">
                              {row.campaign_name}
                            </Link>
                          </td>
                          <td className="p-3">
                            {row.inbox_id ? (
                              <button
                                type="button"
                                onClick={() => openInboxDetail(row.inbox_id)}
                                className="text-sky-700 hover:underline font-mono text-xs"
                              >
                                {row.inbox_email}
                              </button>
                            ) : (
                              <span className="text-xs text-slate-500">{row.inbox_email}</span>
                            )}
                          </td>
                          <td className="p-3 text-xs uppercase text-slate-500">{row.provider}</td>
                          <td className="p-3 text-right tabular-nums">{row.sends}</td>
                          <td className="p-3 text-right tabular-nums">{row.failures}</td>
                          <td className="p-3 text-right tabular-nums">{row.failure_rate_pct}%</td>
                          <td className="p-3"><StatusBadge status={row.health} /></td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </div>
        )}

        {/* TAB 2: SENDER INBOXES */}
        {activeTab === 'inboxes' && (
          <div className="space-y-4">
            {inboxes.length === 0 ? (
              <div className="bg-white rounded-xl border border-slate-200 p-8 text-center text-sm text-slate-500">
                No connected sender inboxes found. Connect an inbox under <Link to="/inboxes" className="text-sky-700 underline">Inboxes</Link>.
              </div>
            ) : (
              <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                {inboxes.map((inb) => {
                  const conn = inb.connection || {};
                  const send = inb.sending || {};
                  const dom = inb.domain_diagnostics || {};
                  return (
                    <div key={inb.id} className="bg-white rounded-xl border border-slate-200 p-5 shadow-sm space-y-4 min-w-0">
                      <div className="flex flex-wrap items-start justify-between gap-2">
                        <div className="min-w-0">
                          <button
                            type="button"
                            onClick={() => openInboxDetail(inb.id)}
                            className="text-base font-bold text-[#062056] hover:underline break-all text-left"
                          >
                            {inb.email}
                          </button>
                          <div className="text-xs text-slate-500 mt-0.5 uppercase">
                            {inb.provider} · Score: {inb.health_score}/100
                          </div>
                        </div>
                        <StatusBadge status={inb.status} />
                      </div>

                      <div className="space-y-1">
                        {(inb.reasons || []).map((r, i) => (
                          <div key={i} className="text-xs text-slate-600">• {r}</div>
                        ))}
                      </div>

                      {/* Connection + Sending metrics */}
                      <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs">
                        <div className="p-2.5 rounded-lg bg-slate-50 border border-slate-100">
                          <div className="text-slate-500">Attempted</div>
                          <div className="font-bold text-slate-900 tabular-nums">{send.total_attempted_sends}</div>
                        </div>
                        <div className="p-2.5 rounded-lg bg-slate-50 border border-slate-100">
                          <div className="text-slate-500">API Accepted</div>
                          <div className="font-bold text-emerald-700 tabular-nums">{send.api_accepted_sends}</div>
                        </div>
                        <div className="p-2.5 rounded-lg bg-slate-50 border border-slate-100">
                          <div className="text-slate-500">Perm. Fails</div>
                          <div className="font-bold text-rose-700 tabular-nums">{send.permanent_failures}</div>
                        </div>
                        <div className="p-2.5 rounded-lg bg-slate-50 border border-slate-100">
                          <div className="text-slate-500">Temp / Quota</div>
                          <div className="font-bold text-amber-700 tabular-nums">
                            {send.temporary_failures + send.rate_limit_errors + send.quota_errors}
                          </div>
                        </div>
                      </div>

                      {/* Sender Domain Auth (SPF/DKIM/DMARC) */}
                      <div className="pt-3 border-t border-slate-100 space-y-2">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span className="text-xs font-semibold text-slate-700">
                            Sender Domain DNS ({dom.domain})
                          </span>
                          <button
                            type="button"
                            onClick={() => handleRefreshDomain(inb.id)}
                            disabled={checkingDomainId === inb.id}
                            className="inline-flex items-center gap-1 text-xs font-medium text-sky-700 hover:underline disabled:opacity-50"
                          >
                            <RiRefreshLine size={13} />
                            {checkingDomainId === inb.id ? 'Checking...' : 'Re-check DNS'}
                          </button>
                        </div>
                        <div className="flex flex-wrap gap-2">
                          <StatusBadge status={dom.spf_status} text={`SPF: ${dom.spf_status}`} />
                          <StatusBadge status={dom.dkim_status} text={`DKIM: ${dom.dkim_status}`} />
                          <StatusBadge status={dom.dmarc_status} text={`DMARC: ${dom.dmarc_status}`} />
                          <StatusBadge status={dom.alignment_status} text={`Align: ${dom.alignment_status}`} />
                        </div>
                        {conn.requires_reconnect && (
                          <div className="text-xs text-rose-700 bg-rose-50 border border-rose-200 rounded-lg px-3 py-2">
                            OAuth reconnection required. Visit <Link to="/inboxes" className="underline font-semibold">Inboxes</Link> to reconnect.
                          </div>
                        )}
                      </div>

                      <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-slate-100 text-xs">
                        <span className="text-slate-500">
                          {inb.campaigns?.length || 0} campaign(s) using this inbox
                        </span>
                        <button
                          type="button"
                          onClick={() => openInboxDetail(inb.id)}
                          className="font-semibold text-[#0B2F70] hover:underline"
                        >
                          Inspect Failures &amp; History →
                        </button>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        )}

        {/* TAB 3: RECIPIENTS & CSV VALIDATION */}
        {activeTab === 'recipients' && (
          <div className="space-y-6">
            {/* CSV Pre-Import Validator */}
            <div className="bg-white rounded-xl border border-slate-200 p-5 shadow-sm space-y-4">
              <div>
                <h2 className="text-base font-semibold text-slate-900">New CSV Upload Protection &amp; Preview</h2>
                <p className="text-xs text-slate-500 mt-0.5">
                  Upload any CSV before importing to validate syntax, duplicates, existing bounces/suppressions, MX records, disposable &amp; role-based addresses.
                </p>
              </div>
              <div className="flex flex-col sm:flex-row sm:items-center gap-3">
                <input
                  type="file"
                  accept=".csv,text/csv"
                  onChange={(e) => {
                    setCsvFile(e.target.files?.[0] || null);
                    setCsvPreview(null);
                  }}
                  className="text-xs file:mr-3 file:py-2 file:px-3 file:rounded-lg file:border-0 file:bg-slate-100 file:text-slate-700 file:font-semibold hover:file:bg-slate-200"
                />
                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    disabled={!csvFile || csvBusy}
                    onClick={handleCsvPreview}
                    className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg bg-[#062056] text-white text-xs font-semibold hover:bg-[#0B2F70] disabled:opacity-50"
                  >
                    <RiUpload2Line size={14} /> {csvBusy ? 'Validating...' : 'Validate CSV'}
                  </button>
                  {csvFile && (
                    <button
                      type="button"
                      disabled={csvBusy}
                      onClick={handleDownloadCsvReport}
                      className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg border border-slate-300 text-slate-700 text-xs font-semibold hover:bg-slate-50 disabled:opacity-50"
                    >
                      <RiDownload2Line size={14} /> Download Report CSV
                    </button>
                  )}
                </div>
              </div>

              {csvPreview && (
                <div className="space-y-3 pt-2 border-t border-slate-100">
                  <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-6 gap-2 text-xs">
                    {Object.entries(csvPreview.counts || {}).map(([k, v]) => (
                      <div key={k} className="p-2.5 rounded-lg bg-slate-50 border border-slate-100">
                        <div className="text-lg font-bold text-slate-900 tabular-nums">{v}</div>
                        <div className="text-[11px] text-slate-500 capitalize">{k.replaceAll('_', ' ')}</div>
                      </div>
                    ))}
                  </div>
                  {(csvPreview.flagged_preview || []).length > 0 && (
                    <div className="overflow-x-auto border border-slate-200 rounded-lg">
                      <table className="min-w-[640px] w-full text-xs">
                        <thead className="bg-slate-50 text-slate-600 font-semibold">
                          <tr>
                            <th className="p-2.5">Row</th>
                            <th className="p-2.5">Email</th>
                            <th className="p-2.5">Status</th>
                            <th className="p-2.5">Eligibility</th>
                            <th className="p-2.5">Reason</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-slate-100">
                          {csvPreview.flagged_preview.slice(0, 50).map((r) => (
                            <tr key={`${r.row_number}-${r.email}`}>
                              <td className="p-2.5">{r.row_number}</td>
                              <td className="p-2.5 font-mono">{r.email}</td>
                              <td className="p-2.5 font-semibold">{r.status}</td>
                              <td className="p-2.5"><StatusBadge status={r.send_eligibility} /></td>
                              <td className="p-2.5 text-slate-600">{r.failure_reason}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </div>
              )}
            </div>

            {/* Quick Single/Batch Check */}
            <div className="bg-white rounded-xl border border-slate-200 p-5 shadow-sm space-y-3">
              <h3 className="text-sm font-semibold text-slate-900">Quick Recipient Check</h3>
              <div className="flex flex-col sm:flex-row gap-3">
                <textarea
                  rows={2}
                  value={quickEmailsText}
                  onChange={(e) => setQuickEmailsText(e.target.value)}
                  placeholder="Enter one or more emails separated by commas or new lines..."
                  className="flex-1 px-3 py-2 rounded-lg border border-slate-300 text-xs font-mono"
                />
                <button
                  type="button"
                  onClick={handleQuickValidate}
                  className="px-4 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-semibold shrink-0"
                >
                  <RiMailCheckLine size={15} className="mr-1.5" /> Validate Now
                </button>
              </div>
              {quickResults && (
                <div className="space-y-2 pt-2">
                  {quickResults.map((r) => (
                    <div key={r.email} className="p-3 rounded-lg border border-slate-200 bg-slate-50 text-xs flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <span className="font-mono font-semibold text-slate-900">{r.email}</span>
                        <span className="ml-2 text-slate-500">({r.status} · {r.confidence} confidence)</span>
                        {r.failure_reason && <div className="text-slate-600 mt-0.5">{r.failure_reason}</div>}
                      </div>
                      <StatusBadge status={r.send_eligibility} />
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* Persisted Recipient Records */}
            <div className="bg-white rounded-xl border border-slate-200 p-5 shadow-sm space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <h3 className="text-sm font-semibold text-slate-900">Validated Recipient Records ({recipients.total})</h3>
                <div className="flex flex-wrap gap-2">
                  <div className="relative">
                    <RiSearchLine className="absolute left-2.5 top-2.5 text-slate-400" size={14} />
                    <input
                      type="text"
                      placeholder="Search email..."
                      value={recFilters.q}
                      onChange={(e) => setRecFilters({ ...recFilters, q: e.target.value })}
                      className="pl-8 pr-3 py-1.5 rounded-lg border border-slate-300 text-xs"
                    />
                  </div>
                  <select
                    value={recFilters.eligibility}
                    onChange={(e) => setRecFilters({ ...recFilters, eligibility: e.target.value })}
                    className="px-2.5 py-1.5 rounded-lg border border-slate-300 text-xs"
                  >
                    <option value="">All Eligibility</option>
                    <option value="eligible">Eligible</option>
                    <option value="risky">Risky</option>
                    <option value="blocked">Blocked</option>
                    <option value="unknown">Unknown</option>
                  </select>
                </div>
              </div>
              <div className="overflow-x-auto">
                <table className="min-w-[760px] w-full text-xs">
                  <thead className="bg-slate-50 text-slate-600 font-semibold">
                    <tr>
                      <th className="p-2.5">Email</th>
                      <th className="p-2.5">Status</th>
                      <th className="p-2.5">Eligibility</th>
                      <th className="p-2.5">Evidence Source</th>
                      <th className="p-2.5">Reason</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {recipients.items.length === 0 ? (
                      <tr>
                        <td colSpan={5} className="p-6 text-center text-slate-500">
                          No recipient validation records yet.
                        </td>
                      </tr>
                    ) : (
                      recipients.items.map((r) => (
                        <tr key={r.id} className="hover:bg-slate-50">
                          <td className="p-2.5 font-mono text-slate-900">{r.email}</td>
                          <td className="p-2.5 font-semibold">{r.status}</td>
                          <td className="p-2.5"><StatusBadge status={r.send_eligibility} /></td>
                          <td className="p-2.5 text-slate-500">{r.evidence_source}</td>
                          <td className="p-2.5 text-slate-600">{r.failure_reason || '—'}</td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        )}

        {/* TAB 4: SMART RECOMMENDATIONS */}
        {activeTab === 'recommendations' && (
          <div className="space-y-3">
            {recs.length === 0 ? (
              <div className="bg-white rounded-xl border border-slate-200 p-8 text-center text-sm text-slate-500">
                No urgent recommendations detected from current evidence.
              </div>
            ) : (
              recs.map((rec) => (
                <div key={rec.id} className="bg-white rounded-xl border border-slate-200 p-4 sm:p-5 shadow-sm space-y-2">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <StatusBadge status={rec.severity} />
                      <span className="text-sm font-semibold text-slate-900">{rec.problem}</span>
                    </div>
                    <span className="text-[11px] text-slate-400 uppercase">{rec.target_type}</span>
                  </div>
                  <div className="text-xs text-slate-600">
                    <strong>Evidence:</strong> {rec.evidence}
                  </div>
                  <div className="text-xs text-[#0B2F70] font-medium">
                    <strong>Recommended action:</strong> {rec.recommended_action}
                  </div>
                </div>
              ))
            )}
          </div>
        )}
      </div>

      {/* INBOX DETAIL DRAWER */}
      {selectedInboxId !== null && (
        <div
          className="fixed inset-0 z-50 bg-slate-900/50 backdrop-blur-[1px] flex justify-end"
          onClick={() => {
            setSelectedInboxId(null);
            setInboxDetail(null);
          }}
        >
          <div
            className="w-full sm:max-w-xl bg-white h-full max-h-[100dvh] overflow-y-auto p-5 sm:p-6 shadow-xl space-y-5"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between border-b border-slate-200 pb-3">
              <div className="min-w-0">
                <h2 className="text-lg font-bold text-slate-900 truncate">
                  {inboxDetail?.inbox?.email || 'Inbox Diagnostics'}
                </h2>
                <p className="text-xs text-slate-500">Sender health, DNS authentication &amp; failure history</p>
              </div>
              <button
                type="button"
                onClick={() => {
                  setSelectedInboxId(null);
                  setInboxDetail(null);
                }}
                className="p-1.5 rounded-lg hover:bg-slate-100"
              >
                <RiCloseLine size={20} />
              </button>
            </div>

            {!inboxDetail ? (
              <p className="text-sm text-slate-500">Loading inbox diagnostics...</p>
            ) : (
              <>
                <div className="flex flex-wrap items-center gap-2">
                  <StatusBadge status={inboxDetail.inbox.status} />
                  <span className="text-xs font-semibold text-slate-700">
                    Health score: {inboxDetail.inbox.health_score}/100
                  </span>
                </div>

                <div className="p-4 rounded-xl bg-slate-50 border border-slate-200 space-y-2 text-xs">
                  <div className="font-semibold text-slate-800">Google Postmaster Tools (Optional, Free)</div>
                  <p className="text-slate-600">{inboxDetail.inbox.domain_diagnostics?.postmaster_guide?.setup_summary}</p>
                  <ul className="list-disc pl-4 text-slate-500 space-y-0.5">
                    {(inboxDetail.inbox.domain_diagnostics?.postmaster_guide?.limitations || []).map((l, i) => (
                      <li key={i}>{l}</li>
                    ))}
                  </ul>
                </div>

                <div className="space-y-2">
                  <h3 className="text-sm font-semibold text-slate-900">Recent Events &amp; Failures</h3>
                  {(inboxDetail.recent_events || []).length === 0 ? (
                    <p className="text-xs text-slate-500">No recorded delivery or failure events in this window.</p>
                  ) : (
                    inboxDetail.recent_events.map((ev) => (
                      <div key={ev.id} className="p-3 rounded-lg border border-slate-200 text-xs space-y-1">
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-semibold text-slate-900 uppercase">{ev.event_type}</span>
                          <span className="text-[11px] text-slate-400">
                            {ev.occurred_at ? new Date(ev.occurred_at).toLocaleString() : ''}
                          </span>
                        </div>
                        {ev.recipient_email && <div className="font-mono text-slate-600">{ev.recipient_email}</div>}
                        {ev.reason && <div className="text-slate-600">{ev.reason}</div>}
                      </div>
                    ))
                  )}
                </div>
              </>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
