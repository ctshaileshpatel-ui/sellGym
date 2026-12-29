import { useCallback, useEffect, useMemo, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { api, apiCache } from '../api';
import { Button } from '../components/ui/Button';
import { FileUploadArea } from '../components/ui/FileUploadArea';
import { Card } from '../components/ui/Card';
import { useNotify } from '../context/NotificationContext';
import { useConfirm } from '../context/ConfirmContext';
import { useLoading } from '../context/LoadingContext';
import { cn } from '../utils/cn';
import { stageBadgeMeta } from '../components/ClientCrmCard';

const STATUS_OPTIONS = [
  { value: 'all', label: 'All statuses' },
  { value: 'active', label: 'Active' },
  { value: 'contacted', label: 'Contacted' },
  { value: 'completed', label: 'Completed' },
  { value: 'bounced', label: 'Bounced' },
  { value: 'unsubscribed', label: 'Unsubscribed' },
  { value: 'wrong_person', label: 'Wrong person' },
  { value: 'invalid', label: 'Verify: Invalid' },
  { value: 'replied', label: 'Has reply' },
];

const INTEREST_FILTER_OPTIONS = [
  { value: 'all', label: 'All interest' },
  { value: 'unset', label: 'No interest set' },
  { value: 'interested', label: 'Interested' },
  { value: 'not_interested', label: 'Not interested' },
  { value: 'out_of_office', label: 'Out of office' },
  { value: 'auto_reply', label: 'Auto-reply' },
];

const STAGE_FILTER_OPTIONS = [
  { value: 'all', label: 'All stages' },
  { value: 'active', label: 'Active' },
  { value: 'prospect', label: 'Prospect' },
  { value: 'follow_up', label: 'Follow-Up' },
  { value: 'renewal_due', label: 'Renewal Due' },
  { value: 'at_risk', label: 'At Risk' },
  { value: 'past_client', label: 'Past Client' },
];

const COUNTRY_FILTER_OPTIONS = [
  { value: 'all', label: 'All countries' },
  { value: 'IN', label: 'India (IN)' },
  { value: 'US', label: 'United States (US)' },
  { value: 'GB', label: 'United Kingdom (GB)' },
  { value: 'AU', label: 'Australia (AU)' },
  { value: 'CA', label: 'Canada (CA)' },
  { value: 'AE', label: 'UAE (AE)' },
  { value: 'DE', label: 'Germany (DE)' },
  { value: 'SG', label: 'Singapore (SG)' },
];

const DATE_FILTER_OPTIONS = [
  { value: 'all', label: 'All contacts' },
  { value: 'any', label: 'Has any key date' },
  { value: 'renewal', label: 'Has renewal / payment date' },
  { value: 'followup', label: 'Has follow-up date' },
  { value: 'birthday', label: 'Has birthday' },
  { value: 'anniversary', label: 'Has anniversary' },
];

const TAB_ALL = 'all';
const TAB_BOUNCED = 'bounced';

function formatEnrolled(campaigns) {
  if (!campaigns?.length) return '—';
  const dates = campaigns.map((c) => new Date(c.enrolled_at).getTime()).filter(Number.isFinite);
  if (!dates.length) return '—';
  return new Date(Math.min(...dates)).toLocaleDateString();
}

function statusPillClass(status) {
  switch (status) {
    case 'active':
    case 'contacted':
      return 'bg-emerald-50 text-emerald-800 border border-emerald-200';
    case 'completed':
      return 'bg-blue-50 text-blue-800 border border-blue-200';
    case 'unsubscribed':
    case 'wrong_person':
      return 'bg-slate-100 text-slate-700 border border-slate-200';
    case 'bounced':
    case 'invalid':
      return 'bg-rose-50 text-rose-800 border border-rose-200';
    default:
      return 'bg-slate-100 text-slate-700 border border-slate-200';
  }
}

function inferCountryLabel(lead) {
  if (lead.country_code) return lead.country_code.toUpperCase();
  if (lead.country_name) return lead.country_name;
  const tz = lead.timezone || '';
  if (tz.startsWith('Asia/Kolkata')) return 'IN';
  if (tz.startsWith('Asia/Dubai')) return 'AE';
  if (tz.startsWith('Europe/London')) return 'GB';
  if (tz.startsWith('Europe/Berlin')) return 'DE';
  if (tz.startsWith('Australia/')) return 'AU';
  if (tz.startsWith('America/Toronto') || tz.startsWith('America/Vancouver')) return 'CA';
  if (tz.startsWith('America/')) return 'US';
  if (tz.startsWith('Asia/Singapore')) return 'SG';
  return '';
}

function buildLeadsQueryParams({
  tab,
  debouncedSearch,
  statusFilter,
  interestFilter,
  campaignFilter,
  stageFilter,
  countryFilter,
  dateFilter,
}) {
  const params = new URLSearchParams();
  if (debouncedSearch) params.set('q', debouncedSearch);
  if (tab === TAB_BOUNCED) params.set('bad_only', 'true');
  if (tab === TAB_ALL && statusFilter !== 'all') params.set('status', statusFilter);
  if (interestFilter && interestFilter !== 'all') params.set('interest', interestFilter);
  if (campaignFilter && campaignFilter !== 'all') params.set('campaign_id', campaignFilter);
  if (stageFilter && stageFilter !== 'all') params.set('stage', stageFilter);
  if (countryFilter && countryFilter !== 'all') params.set('country', countryFilter);
  if (dateFilter && dateFilter !== 'all') params.set('has_dates', dateFilter);
  return params;
}

export default function Leads() {
  const [searchParams, setSearchParams] = useSearchParams();
  const tab = searchParams.get('tab') === TAB_BOUNCED ? TAB_BOUNCED : TAB_ALL;

  const setTab = (next) => {
    const p = new URLSearchParams(searchParams);
    if (next === TAB_ALL) p.delete('tab');
    else p.set('tab', next);
    setSearchParams(p);
  };

  const initialCached = apiCache.get('/leads/page?page=1&page_size=100');
  const [leads, setLeads] = useState(() => initialCached?.items || []);
  const [campaigns, setCampaigns] = useState([]);
  const [upcoming, setUpcoming] = useState({ events: [], stage_counts: {} });
  const [showUpcoming, setShowUpcoming] = useState(false);

  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState('all');
  const [interestFilter, setInterestFilter] = useState('all');
  const [campaignFilter, setCampaignFilter] = useState(() => searchParams.get('campaign_id') || 'all');
  const [stageFilter, setStageFilter] = useState('all');
  const [countryFilter, setCountryFilter] = useState('all');
  const [dateFilter, setDateFilter] = useState('all');

  const [leadsPage, setLeadsPage] = useState(1);
  const [leadsTotal, setLeadsTotal] = useState(() => initialCached?.total || 0);
  const [leadsHasMore, setLeadsHasMore] = useState(() => !!initialCached?.has_more);
  const [selectedIds, setSelectedIds] = useState(() => new Set());
  const [allSelected, setAllSelected] = useState(false);
  const [excludedIds, setExcludedIds] = useState(() => new Set());
  const [emailDrafts, setEmailDrafts] = useState({});
  const [bulkEnrollmentStatus, setBulkEnrollmentStatus] = useState('active');
  const [debouncedSearch, setDebouncedSearch] = useState('');

  const notify = useNotify();
  const confirm = useConfirm();
  const loading = useLoading();

  useEffect(() => {
    const t = setTimeout(() => setDebouncedSearch(search.trim()), 300);
    return () => clearTimeout(t);
  }, [search]);

  // Fetch campaigns dropdown + CRM upcoming summary cleanly
  useEffect(() => {
    api.get('/campaigns')
      .then((res) => setCampaigns(Array.isArray(res) ? res : res?.items || []))
      .catch(() => {});
    api.get('/crm/upcoming?days=30')
      .then((res) => setUpcoming({ events: res?.events || [], stage_counts: res?.stage_counts || {} }))
      .catch(() => {});
  }, []);

  const LEADS_PAGE_SIZE = 100;

  const loadLeads = useCallback(async (page = 1, resetSelection = false, signal) => {
    if (signal?.aborted) return;
    const params = buildLeadsQueryParams({
      tab,
      debouncedSearch,
      statusFilter,
      interestFilter,
      campaignFilter,
      stageFilter,
      countryFilter,
      dateFilter,
    });
    params.set('page', String(page));
    params.set('page_size', String(LEADS_PAGE_SIZE));
    const qs = params.toString();
    const url = '/leads/page' + (qs ? `?${qs}` : '');
    const cached = apiCache.get(url);
    if (cached && Array.isArray(cached.items)) {
      setLeadsTotal(cached.total || 0);
      setLeadsHasMore(!!cached.has_more);
      setLeadsPage(cached.page || page);
      setLeads(cached.items);
    }
    const showedOverlay = !cached;
    if (showedOverlay) loading.start();
    try {
      const data = await api.get(url, { signal });
      if (signal?.aborted) return;
      const rows = Array.isArray(data?.items) ? data.items : [];
      setLeadsTotal(data?.total || 0);
      setLeadsHasMore(!!data?.has_more);
      setLeadsPage(data?.page || page);
      setLeads(rows);
      if (resetSelection) {
        setSelectedIds(new Set());
        setAllSelected(false);
        setExcludedIds(new Set());
      }
      setEmailDrafts((prev) => {
        const next = { ...prev };
        rows.forEach((l) => {
          if (next[l.id] === undefined) next[l.id] = l.email;
        });
        return next;
      });
    } catch (e) {
      if (e.name === 'AbortError' || signal?.aborted) return;
      notify({ type: 'error', message: e.message || 'Failed to load contacts' });
    } finally {
      if (showedOverlay) loading.stop();
    }
  }, [debouncedSearch, statusFilter, interestFilter, campaignFilter, stageFilter, countryFilter, dateFilter, tab, loading, notify]);

  useEffect(() => {
    const controller = new AbortController();
    loadLeads(1, true, controller.signal);
    return () => controller.abort();
  }, [loadLeads]);

  const hasActiveFilters =
    Boolean(debouncedSearch) ||
    statusFilter !== 'all' ||
    interestFilter !== 'all' ||
    campaignFilter !== 'all' ||
    stageFilter !== 'all' ||
    countryFilter !== 'all' ||
    dateFilter !== 'all';

  const resetFilters = () => {
    setSearch('');
    setDebouncedSearch('');
    setStatusFilter('all');
    setInterestFilter('all');
    setCampaignFilter('all');
    setStageFilter('all');
    setCountryFilter('all');
    setDateFilter('all');
  };

  const visibleIds = useMemo(() => leads.map((l) => l.id), [leads]);

  const toggleOne = (id) => {
    if (allSelected) {
      setExcludedIds((prev) => {
        const n = new Set(prev);
        if (n.has(id)) n.delete(id);
        else n.add(id);
        return n;
      });
    } else {
      setSelectedIds((prev) => {
        const n = new Set(prev);
        if (n.has(id)) n.delete(id);
        else n.add(id);
        return n;
      });
    }
  };

  const selectAllLeads = () => {
    setAllSelected(true);
    setSelectedIds(new Set());
    setExcludedIds(new Set());
  };

  const clearLeadSelection = () => {
    setAllSelected(false);
    setSelectedIds(new Set());
    setExcludedIds(new Set());
  };

  const togglePageSelection = (checked) => {
    if (allSelected) {
      setExcludedIds((prev) => {
        const n = new Set(prev);
        visibleIds.forEach((id) => {
          if (checked) n.delete(id);
          else n.add(id);
        });
        return n;
      });
    } else {
      setSelectedIds((prev) => {
        const n = new Set(prev);
        visibleIds.forEach((id) => {
          if (checked) n.add(id);
          else n.delete(id);
        });
        return n;
      });
    }
  };

  const pageSelectedCount = visibleIds.filter((id) =>
    allSelected ? !excludedIds.has(id) : selectedIds.has(id)
  ).length;
  const pageFullySelected = visibleIds.length > 0 && pageSelectedCount === visibleIds.length;
  const selectedCount = allSelected ? Math.max(0, leadsTotal - excludedIds.size) : selectedIds.size;

  const selectionFilters = () => {
    const params = buildLeadsQueryParams({
      tab,
      debouncedSearch,
      statusFilter,
      interestFilter,
      campaignFilter,
      stageFilter,
      countryFilter,
      dateFilter,
    });
    const cid = params.get('campaign_id');
    return {
      q: params.get('q') || null,
      status: params.get('status') || null,
      bad_only: params.get('bad_only') === 'true',
      interest: params.get('interest') || null,
      campaign_id: cid ? Number(cid) : null,
      stage: params.get('stage') || null,
      country: params.get('country') || null,
      has_dates: params.get('has_dates') || null,
    };
  };

  const selectionPayload = () => ({
    all_selected: allSelected,
    lead_ids: [...selectedIds],
    excluded_ids: [...excludedIds],
    filters: selectionFilters(),
  });

  const handleBulkDelete = async () => {
    if (!selectedCount) return;
    const ok = await confirm(
      `Permanently delete ${selectedCount.toLocaleString()} contact(s)? This removes enrollments and email history for those contacts.`,
    );
    if (!ok) return;
    loading.start();
    try {
      const res = await api.post('/leads/bulk-delete-selection', selectionPayload());
      notify({ type: 'success', message: `Deleted ${res.deleted ?? selectedCount} contact(s).` });
      await loadLeads(1, true);
    } catch (e) {
      notify({ type: 'error', message: e.message || 'Delete failed' });
    } finally {
      loading.stop();
    }
  };

  const handleBulkStatus = async () => {
    if (!selectedCount) return;
    const ok = await confirm(
      `Set enrollment to “${bulkEnrollmentStatus}” on every campaign for ${selectedCount.toLocaleString()} contact(s)?`,
    );
    if (!ok) return;
    loading.start();
    try {
      const res = await api.post('/leads/bulk-status', {
        ...selectionPayload(),
        enrollment_status: bulkEnrollmentStatus,
      });
      notify({ type: 'success', message: `Updated ${res.updated ?? selectedCount} enrollment(s).` });
      await loadLeads(1, true);
    } catch (e) {
      notify({ type: 'error', message: e.message || 'Update failed' });
    } finally {
      loading.stop();
    }
  };

  const handleBulkReenroll = async () => {
    if (allSelected) {
      notify({ type: 'info', message: 'Select individual rows to edit corrected emails before re-enrolling.' });
      return;
    }
    const targets = [...selectedIds]
      .map((id) => leads.find((l) => l.id === id))
      .filter(Boolean)
      .filter((l) => l.email_verification_status === 'invalid' || (l.campaigns || []).some((c) => c.status === 'bounced'));
    if (!targets.length) {
      notify({ type: 'info', message: 'Select bounced or invalid contacts to re-enroll with a corrected email.' });
      return;
    }
    const ok = await confirm(`Re-enroll ${targets.length} contact(s) using the updated email values?`);
    if (!ok) return;
    loading.start();
    try {
      const items = targets.map((l) => ({ lead_id: l.id, email: (emailDrafts[l.id] ?? l.email).trim() })).filter((r) => r.email);
      const res = await api.post('/leads/bulk-recover', { items, verify_email: true });
      notify({ type: 'success', message: `Recovery started for ${res.recovered ?? 0} contact(s).` });
      await loadLeads(1, true);
    } catch (e) {
      notify({ type: 'error', message: e.message || 'Re-enroll failed' });
    } finally {
      loading.stop();
    }
  };

  const recoverOne = async (lead) => {
    const email = (emailDrafts[lead.id] ?? lead.email).trim();
    if (!email) return notify({ type: 'error', message: 'Enter an email address.' });
    loading.start();
    try {
      await api.post(`/leads/${lead.id}/recover`, { email, verify_email: true });
      notify({ type: 'success', message: 'Contact updated.' });
      await loadLeads(1, true);
    } catch (e) {
      notify({ type: 'error', message: e.message || 'Recovery failed' });
    } finally {
      loading.stop();
    }
  };

  const markActiveOne = async (lead) => {
    loading.start();
    try {
      await api.patch(`/leads/${lead.id}`, { enrollment_status: 'active' });
      notify({ type: 'success', message: 'All enrollments set to active.' });
      await loadLeads(1, true);
    } catch (e) {
      notify({ type: 'error', message: e.message || 'Update failed' });
    } finally {
      loading.stop();
    }
  };

  const exportCsv = async () => {
    const params = buildLeadsQueryParams({
      tab,
      debouncedSearch,
      statusFilter,
      interestFilter,
      campaignFilter,
      stageFilter,
      countryFilter,
      dateFilter,
    });
    const qs = params.toString();
    loading.start();
    try {
      const res = await api.download('/leads/export' + (qs ? `?${qs}` : ''));
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = tab === TAB_BOUNCED ? 'contacts-bounced-invalid.csv' : 'contacts-export.csv';
      a.click();
      URL.revokeObjectURL(url);
      notify({ type: 'success', message: 'CSV downloaded.' });
    } catch (e) {
      notify({ type: 'error', message: e.message || 'Export failed' });
    } finally {
      loading.stop();
    }
  };

  const importRecoverCsv = async (file) => {
    const ok = await confirm('Recover contacts from this CSV? Expected columns: id,email.');
    if (!ok) return;
    loading.start();
    try {
      const res = await api.upload('/leads/recover-import?verify_emails=true', file);
      notify({ type: 'success', message: `Recovered ${res.recovered ?? 0} contact(s).` });
      await loadLeads(1, true);
    } catch (e) {
      notify({ type: 'error', message: e.message || 'Import failed.' });
    } finally {
      loading.stop();
    }
  };

  const stageCounts = upcoming.stage_counts || {};

  return (
    <div className="min-h-0 flex-1 overflow-y-auto px-4 sm:px-6 lg:px-8 pt-6 pb-24 space-y-5 bg-[#F4F6FB]">
      {/* Header */}
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl sm:text-3xl font-extrabold tracking-tight text-[#062056]">
            Contacts &amp; Leads
          </h1>
          <p className="text-sm text-slate-500 max-w-2xl mt-0.5">
            One unified CRM for every contact — filter by campaign, stage, country, status, or key dates. Click any contact to edit tags, renewal/payment dates, birthdays, and notes.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            onClick={() => setShowUpcoming((v) => !v)}
            className="rounded-xl border border-slate-200 bg-white px-3.5 py-2 text-xs font-bold text-[#062056] hover:bg-slate-50 shadow-sm"
          >
            Upcoming Dates ({upcoming.events.length})
          </button>
          <Button type="button" variant="outline" size="sm" onClick={exportCsv} disabled={!leads.length}>
            Export CSV
          </Button>
          <FileUploadArea
            size="sm"
            accept=".csv,text/csv"
            onChange={(e) => {
              const f = e.target.files?.[0];
              e.target.value = '';
              if (f) importRecoverCsv(f);
            }}
          >
            Import recovery CSV
          </FileUploadArea>
        </div>
      </div>

      {/* Properly spaced Stage Summary Pills (fixes "Active599" spacing bug!) */}
      <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3">
        {[
          { key: 'active', label: 'Active' },
          { key: 'prospect', label: 'Prospect' },
          { key: 'follow_up', label: 'Follow-Up' },
          { key: 'renewal_due', label: 'Renewal Due' },
          { key: 'at_risk', label: 'At Risk' },
          { key: 'past_client', label: 'Past Client' },
        ].map((st) => {
          const isSelected = stageFilter === st.key;
          return (
            <button
              key={st.key}
              type="button"
              onClick={() => setStageFilter(isSelected ? 'all' : st.key)}
              className={cn(
                'rounded-2xl border bg-white px-4 py-3 text-left transition shadow-sm flex items-center justify-between gap-2',
                isSelected ? 'border-[#062056] ring-2 ring-[#062056]/15' : 'border-slate-200 hover:border-slate-300',
              )}
            >
              <span className="text-xs font-semibold text-slate-600">{st.label}</span>
              <span className="text-lg font-extrabold text-[#062056] tabular-nums">
                {stageCounts[st.key] ?? 0}
              </span>
            </button>
          );
        })}
      </div>

      {/* Toggleable Upcoming Dates Strip */}
      {showUpcoming && (
        <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm space-y-2.5">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-bold text-[#062056]">Upcoming Renewals, Follow-Ups &amp; Occasions (Next 30 Days)</h2>
            <button type="button" onClick={() => setShowUpcoming(false)} className="text-xs font-semibold text-slate-500 hover:text-slate-800">
              Hide
            </button>
          </div>
          {upcoming.events.length === 0 ? (
            <p className="text-xs text-slate-500">
              No dates scheduled in the next 30 days. Click any contact below to add renewal, payment, birthday, or follow-up dates.
            </p>
          ) : (
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2.5">
              {upcoming.events.slice(0, 9).map((ev, i) => (
                <Link
                  key={`${ev.lead_id}-${ev.event_type}-${i}`}
                  to={`/leads/${ev.lead_id}`}
                  className="rounded-xl border border-slate-200 bg-[#F8FAFC] hover:border-indigo-300 p-3 flex items-center justify-between gap-2 !no-underline"
                >
                  <div className="min-w-0">
                    <div className="text-xs font-bold text-[#062056] truncate">{ev.name}</div>
                    <div className="text-[11px] text-slate-500 capitalize">{ev.event_type.replace('_', ' ')} · {ev.date}</div>
                  </div>
                  <span className={cn(
                    'shrink-0 px-2 py-0.5 rounded-full text-[10px] font-bold',
                    ev.overdue ? 'bg-rose-50 text-rose-700 border border-rose-200' : 'bg-emerald-50 text-emerald-700 border border-emerald-200',
                  )}>
                    {ev.overdue ? `${Math.abs(ev.days_away)}d late` : ev.days_away === 0 ? 'Today' : `${ev.days_away}d`}
                  </span>
                </Link>
              ))}
            </div>
          )}
        </div>
      )}

      {/* Tabs */}
      <div className="flex flex-wrap gap-2">
        <button
          type="button"
          onClick={() => setTab(TAB_ALL)}
          className={cn(
            'rounded-xl border text-xs font-semibold px-3.5 py-2 transition-all',
            tab === TAB_ALL
              ? 'bg-[#062056] text-white border-[#062056] shadow-sm'
              : 'bg-white text-slate-600 border-slate-200 hover:border-slate-300 hover:text-[#062056]',
          )}
        >
          All contacts
        </button>
        <button
          type="button"
          onClick={() => setTab(TAB_BOUNCED)}
          className={cn(
            'rounded-xl border text-xs font-semibold px-3.5 py-2 transition-all',
            tab === TAB_BOUNCED
              ? 'bg-[#062056] text-white border-[#062056] shadow-sm'
              : 'bg-white text-slate-600 border-slate-200 hover:border-slate-300 hover:text-[#062056]',
          )}
        >
          Bounced &amp; Invalid
        </button>
      </div>

      {/* Unified Filter Bar (Search + Campaign + Stage + Country + Key Dates + Status + Interest) */}
      <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm space-y-3">
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3">
          <div className="lg:col-span-1">
            <label htmlFor="leads-search-input" className="block text-[10px] font-bold uppercase tracking-wider text-slate-400 mb-1">Search</label>
            <input
              id="leads-search-input"
              type="text"
              placeholder="Name, email, company…"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              className="w-full rounded-xl border border-slate-200 bg-[#F8FAFC] px-3 py-2 text-xs text-slate-800 focus:bg-white focus:border-[#062056] focus:outline-none focus:ring-2 focus:ring-[#062056]/10"
            />
          </div>

          <div>
            <label htmlFor="leads-campaign-filter" className="block text-[10px] font-bold uppercase tracking-wider text-slate-400 mb-1">Campaign</label>
            <select
              id="leads-campaign-filter"
              value={campaignFilter}
              onChange={(e) => setCampaignFilter(e.target.value)}
              className="w-full rounded-xl border border-slate-200 bg-[#F8FAFC] px-3 py-2 text-xs text-slate-800 focus:bg-white focus:border-[#062056] focus:outline-none"
            >
              <option value="all">All campaigns</option>
              {campaigns.map((c) => (
                <option key={c.id} value={String(c.id)}>{c.name}</option>
              ))}
            </select>
          </div>

          <div>
            <label htmlFor="leads-stage-filter" className="block text-[10px] font-bold uppercase tracking-wider text-slate-400 mb-1">CRM Stage</label>
            <select
              id="leads-stage-filter"
              value={stageFilter}
              onChange={(e) => setStageFilter(e.target.value)}
              className="w-full rounded-xl border border-slate-200 bg-[#F8FAFC] px-3 py-2 text-xs text-slate-800 focus:bg-white focus:border-[#062056] focus:outline-none"
            >
              {STAGE_FILTER_OPTIONS.map((o) => (
                <option key={o.value} value={o.value}>{o.label}</option>
              ))}
            </select>
          </div>

          <div>
            <label htmlFor="leads-country-filter" className="block text-[10px] font-bold uppercase tracking-wider text-slate-400 mb-1">Country</label>
            <select
              id="leads-country-filter"
              value={countryFilter}
              onChange={(e) => setCountryFilter(e.target.value)}
              className="w-full rounded-xl border border-slate-200 bg-[#F8FAFC] px-3 py-2 text-xs text-slate-800 focus:bg-white focus:border-[#062056] focus:outline-none"
            >
              {COUNTRY_FILTER_OPTIONS.map((o) => (
                <option key={o.value} value={o.value}>{o.label}</option>
              ))}
            </select>
          </div>

          <div>
            <label htmlFor="leads-date-filter" className="block text-[10px] font-bold uppercase tracking-wider text-slate-400 mb-1">Key Dates</label>
            <select
              id="leads-date-filter"
              value={dateFilter}
              onChange={(e) => setDateFilter(e.target.value)}
              className="w-full rounded-xl border border-slate-200 bg-[#F8FAFC] px-3 py-2 text-xs text-slate-800 focus:bg-white focus:border-[#062056] focus:outline-none"
            >
              {DATE_FILTER_OPTIONS.map((o) => (
                <option key={o.value} value={o.value}>{o.label}</option>
              ))}
            </select>
          </div>
        </div>

        {tab === TAB_ALL && (
          <div className="flex flex-wrap gap-1.5 items-center pt-2 border-t border-slate-100">
            <span className="text-[11px] font-bold uppercase tracking-wider text-slate-400 mr-1">Status</span>
            {STATUS_OPTIONS.map((o) => (
              <button
                key={o.value}
                type="button"
                onClick={() => setStatusFilter(o.value)}
                className={cn(
                  'rounded-full border text-xs font-semibold px-2.5 py-1 transition-colors whitespace-nowrap',
                  statusFilter === o.value
                    ? 'bg-[#062056] text-white border-[#062056]'
                    : 'bg-white text-slate-600 border-slate-200 hover:border-[#062056]/40 hover:text-[#062056]',
                )}
              >
                {o.label}
              </button>
            ))}
          </div>
        )}

        <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-slate-100">
          <div className="flex flex-wrap gap-1.5 items-center">
            <span className="text-[11px] font-bold uppercase tracking-wider text-slate-400 mr-1">Interest</span>
            {INTEREST_FILTER_OPTIONS.map((o) => (
              <button
                key={o.value}
                type="button"
                onClick={() => setInterestFilter(o.value)}
                className={cn(
                  'rounded-full border text-xs font-semibold px-2.5 py-1 transition-colors whitespace-nowrap',
                  interestFilter === o.value
                    ? 'bg-emerald-600 text-white border-emerald-600'
                    : 'bg-white text-slate-600 border-slate-200 hover:border-emerald-400 hover:bg-emerald-50/60',
                )}
              >
                {o.label}
              </button>
            ))}
          </div>
          {hasActiveFilters && (
            <button
              type="button"
              onClick={resetFilters}
              className="text-xs font-bold text-rose-600 hover:underline"
            >
              Clear all filters
            </button>
          )}
        </div>
      </div>

      {tab === TAB_BOUNCED && (
        <Card className="p-4 bg-amber-50 border-amber-200">
          <p className="text-sm text-amber-900">
            Edit the email for each row, then <strong>Save &amp; recover</strong>. Export bad addresses to clean them elsewhere, then import a CSV with columns <code className="font-mono text-xs">id,email</code>.
          </p>
        </Card>
      )}

      {selectedCount > 0 && (
        <Card className="p-4 flex flex-wrap gap-3 items-center bg-white border-slate-200">
          <span className="text-sm font-bold text-[#062056]">{selectedCount} selected</span>
          <Button type="button" variant="destructive" size="sm" onClick={handleBulkDelete}>
            Delete
          </Button>
          <div className="flex flex-wrap items-center gap-2">
            <select
              className="rounded-xl border border-slate-200 bg-[#F8FAFC] text-sm px-3 py-1.5"
              value={bulkEnrollmentStatus}
              onChange={(e) => setBulkEnrollmentStatus(e.target.value)}
            >
              <option value="active">active</option>
              <option value="contacted">contacted</option>
              <option value="completed">completed</option>
              <option value="bounced">bounced</option>
              <option value="unsubscribed">unsubscribed</option>
              <option value="wrong_person">wrong person</option>
            </select>
            <Button type="button" variant="outline" size="sm" onClick={handleBulkStatus}>
              Apply enrollment
            </Button>
          </div>
          <Button type="button" variant="default" size="sm" onClick={handleBulkReenroll}>
            Re-enroll (recover)
          </Button>
        </Card>
      )}

      {/* Unified Contacts & Leads Table */}
      <Card variant="elevated" className="overflow-x-auto max-w-full min-w-0 p-0 bg-white border border-slate-200 rounded-2xl">
        <div className="px-4 py-3 text-xs font-semibold text-slate-500 border-b border-slate-100 flex items-center justify-between">
          <span>
            Showing {leads.length} of {leadsTotal.toLocaleString()} contact{leadsTotal !== 1 ? 's' : ''}
            {tab === TAB_BOUNCED ? ' (bounced or invalid)' : ''}
          </span>
        </div>

        {pageFullySelected && !allSelected && (
          <div className="mx-4 mt-3 flex items-center justify-between rounded-xl border border-[#062056]/20 bg-[#062056]/5 px-4 py-2.5 text-xs font-medium text-[#062056]">
            <span>All {pageSelectedCount} contacts on this page are selected.</span>
            <button type="button" className="font-bold text-[#0B2F70] hover:underline" onClick={selectAllLeads}>
              Select all {leadsTotal.toLocaleString()} contacts
            </button>
          </div>
        )}

        {allSelected && (
          <div className="mx-4 mt-3 flex items-center justify-between rounded-xl border border-[#062056]/20 bg-[#062056]/5 px-4 py-2.5 text-xs font-medium text-[#062056]">
            <span>{(leadsTotal - excludedIds.size).toLocaleString()} of {leadsTotal.toLocaleString()} contacts selected.</span>
            <button type="button" className="font-bold text-slate-600 hover:underline" onClick={clearLeadSelection}>
              Clear selection
            </button>
          </div>
        )}

        <table className="min-w-max w-full table-auto border-collapse text-sm">
          <thead>
            <tr className="bg-slate-50 text-[11px] font-bold uppercase tracking-wider text-slate-500 text-left">
              <th className="py-3.5 px-4 w-10">
                <input
                  type="checkbox"
                  className="rounded border-slate-300 text-[#062056] focus:ring-[#0B2F70]"
                  checked={pageFullySelected}
                  onChange={(e) => togglePageSelection(e.target.checked)}
                  aria-label="Select all"
                />
              </th>
              <th className="py-3.5 px-3">Contact</th>
              <th className="py-3.5 px-3">Stage</th>
              <th className="py-3.5 px-3">Country</th>
              <th className="py-3.5 px-3">Key Dates</th>
              <th className="py-3.5 px-3">Status</th>
              <th className="py-3.5 px-3">Campaigns</th>
              <th className="py-3.5 px-4">Enrolled</th>
              {tab === TAB_BOUNCED && <th className="py-3.5 px-3 min-w-[200px]">New email</th>}
              {tab === TAB_BOUNCED && <th className="py-3.5 px-4 w-44">Actions</th>}
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {leads.length === 0 ? (
              <tr>
                <td colSpan={tab === TAB_BOUNCED ? 10 : 8} className="p-8 text-center text-slate-500 text-sm">
                  No contacts match these filters.
                </td>
              </tr>
            ) : (
              leads.map((l) => {
                const stMeta = stageBadgeMeta(l.client_stage || 'active');
                const countryLbl = inferCountryLabel(l);
                return (
                  <tr key={l.id} className="hover:bg-slate-50/80 transition-colors">
                    <td className="py-3 px-4 align-top">
                      <input
                        type="checkbox"
                        className="rounded border-slate-300 text-[#062056] focus:ring-[#0B2F70]"
                        checked={allSelected ? !excludedIds.has(l.id) : selectedIds.has(l.id)}
                        onChange={() => toggleOne(l.id)}
                        aria-label={`Select ${l.email}`}
                      />
                    </td>
                    <td className="py-3 px-3 align-top">
                      <Link to={`/leads/${l.id}`} className="font-bold text-[#062056] hover:text-indigo-700 text-sm block !no-underline">
                        {l.name || l.email}
                      </Link>
                      <div className="font-mono text-xs text-slate-500">{l.email}</div>
                      {l.company && <div className="text-[11px] text-slate-400">{l.company}</div>}
                    </td>
                    <td className="py-3 px-3 align-top">
                      <span className={cn('inline-flex px-2.5 py-0.5 rounded-full text-[11px] font-semibold border whitespace-nowrap', stMeta.cls)}>
                        {stMeta.label}
                      </span>
                    </td>
                    <td className="py-3 px-3 align-top">
                      {countryLbl ? (
                        <span className="inline-flex px-2 py-0.5 rounded-md bg-slate-100 text-slate-700 text-[11px] font-bold">
                          {countryLbl}
                        </span>
                      ) : (
                        <span className="text-slate-400 text-xs">—</span>
                      )}
                    </td>
                    <td className="py-3 px-3 align-top text-xs text-slate-600 whitespace-nowrap">
                      {l.renewal_date && <div><span className="text-slate-400">Ren:</span> {l.renewal_date}</div>}
                      {l.next_followup_date && <div><span className="text-slate-400">F/U:</span> {l.next_followup_date}</div>}
                      {l.birthday && <div><span className="text-slate-400">Bday:</span> {l.birthday}</div>}
                      {!l.renewal_date && !l.next_followup_date && !l.birthday && (
                        <Link to={`/leads/${l.id}`} className="text-[11px] text-indigo-600 hover:underline">
                          + Add dates
                        </Link>
                      )}
                    </td>
                    <td className="py-3 px-3 align-top">
                      <div className="flex flex-wrap gap-1">
                        {l.email_verification_status && (
                          <span className={cn('rounded-full px-2 py-0.5 text-[11px] font-semibold', statusPillClass(l.email_verification_status))}>
                            verify: {l.email_verification_status}
                          </span>
                        )}
                        {(l.campaigns || []).slice(0, 2).map((c) => (
                          <span
                            key={c.campaign_id}
                            className={cn('rounded-full px-2 py-0.5 text-[11px] font-semibold', statusPillClass(c.status))}
                          >
                            {c.status}
                          </span>
                        ))}
                        {!(l.campaigns || []).length && !l.email_verification_status && (
                          <span className="text-slate-400 text-xs">—</span>
                        )}
                      </div>
                    </td>
                    <td className="py-3 px-3 align-top">
                      <div className="flex flex-wrap gap-1.5 max-w-xs">
                        {(l.campaigns || []).map((c) => (
                          <Link
                            key={c.campaign_id}
                            to={`/campaigns/${c.campaign_id}#leads`}
                            className="bg-indigo-50 text-indigo-800 border border-indigo-200 rounded-full px-2.5 py-0.5 text-xs font-semibold hover:bg-indigo-100 !no-underline"
                          >
                            {c.campaign_name}
                          </Link>
                        ))}
                        {!(l.campaigns || []).length && <span className="text-slate-400 text-xs">—</span>}
                      </div>
                    </td>
                    <td className="py-3 px-4 align-top text-xs text-slate-600 whitespace-nowrap">
                      {formatEnrolled(l.campaigns)}
                    </td>
                    {tab === TAB_BOUNCED && (
                      <td className="py-3 px-3 align-top">
                        <input
                          type="email"
                          className="w-full rounded-lg border border-slate-300 text-xs px-2.5 py-1.5"
                          value={emailDrafts[l.id] ?? l.email}
                          onChange={(e) => setEmailDrafts((prev) => ({ ...prev, [l.id]: e.target.value }))}
                        />
                      </td>
                    )}
                    {tab === TAB_BOUNCED && (
                      <td className="py-3 px-4 align-top space-y-1">
                        <Button type="button" size="sm" variant="default" onClick={() => recoverOne(l)}>
                          Save &amp; recover
                        </Button>
                        <Button type="button" size="sm" variant="outline" onClick={() => markActiveOne(l)}>
                          Active only
                        </Button>
                      </td>
                    )}
                  </tr>
                );
              })
            )}
          </tbody>
        </table>

        {leadsTotal > 0 && (
          <div className="flex items-center justify-center gap-3 py-4 border-t border-slate-100">
            <Button size="sm" variant="outline" disabled={leadsPage <= 1} onClick={() => loadLeads(leadsPage - 1)}>
              Previous
            </Button>
            <span className="text-xs text-slate-500 font-medium">
              Page {leadsPage} / {Math.ceil(leadsTotal / LEADS_PAGE_SIZE)} · {leadsTotal.toLocaleString()} contacts
            </span>
            <Button size="sm" variant="outline" disabled={!leadsHasMore} onClick={() => loadLeads(leadsPage + 1)}>
              Next
            </Button>
          </div>
        )}
      </Card>
    </div>
  );
}
