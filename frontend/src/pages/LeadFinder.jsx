import { useCallback, useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  RiSearchEyeLine,
  RiAddLine,
  RiPlayLine,
  RiStopCircleLine,
  RiRefreshLine,
  RiDownload2Line,
  RiSendPlaneLine,
  RiShieldCheckLine,
  RiFileCopyLine,
  RiDeleteBinLine,
  RiCloseLine,
  RiInformationLine,
  RiBookmarkLine,
  RiEyeOffLine,
  RiCheckDoubleLine,
  RiAlertLine,
  RiGlobalLine,
} from 'react-icons/ri';
import { api } from '../api';

const DESIGNATION_OPTIONS = [
  { value: 'founder', label: 'Founder' },
  { value: 'co_founder', label: 'Co-Founder' },
  { value: 'ceo', label: 'CEO' },
  { value: 'executive', label: 'C-Suite / VP / Head' },
  { value: 'director', label: 'Director' },
  { value: 'manager', label: 'Manager' },
  { value: 'other_decision_maker', label: 'Owner / Partner' },
];

const PRESET_MAP = {
  founders_only: ['founder', 'co_founder'],
  founders_and_execs: ['founder', 'co_founder', 'ceo', 'executive'],
  decision_makers: ['founder', 'co_founder', 'ceo', 'executive', 'director'],
  all_leadership: DESIGNATION_OPTIONS.map((o) => o.value),
};

const EMPTY_FORM = {
  name: '',
  description: '',
  industriesText: '',
  subIndustriesText: '',
  countriesText: '',
  statesText: '',
  citiesText: '',
  companySizeMin: '',
  companySizeMax: '',
  companyTypesText: '',
  keywordsText: '',
  excludedKeywordsText: '',
  target_designations: ['founder', 'co_founder', 'ceo', 'executive'],
  require_website: true,
  require_public_email: true,
  allow_inferred_email: false,
  exclude_free_emails: true,
  exclude_role_based_emails: false,
  source_mode: 'free',
};

function splitCsvTags(raw) {
  return String(raw || '')
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean);
}

function joinCsvTags(arr) {
  return Array.isArray(arr) ? arr.join(', ') : '';
}

function classificationBadge(cls) {
  if (cls === 'PUBLISHED') {
    return (
      <span className="inline-flex items-center px-2 py-0.5 rounded-full text-xs font-semibold bg-emerald-100 text-emerald-800">
        PUBLISHED
      </span>
    );
  }
  if (cls === 'INFERRED') {
    return (
      <span className="inline-flex items-center px-2 py-0.5 rounded-full text-xs font-semibold bg-amber-100 text-amber-800">
        INFERRED
      </span>
    );
  }
  return (
    <span className="inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium bg-slate-100 text-slate-600">
      NONE
    </span>
  );
}

function verificationBadge(status) {
  const s = (status || '').toUpperCase();
  const styles = {
    VERIFIED: 'bg-emerald-100 text-emerald-800',
    PUBLISHED: 'bg-teal-100 text-teal-800',
    INFERRED: 'bg-amber-100 text-amber-800',
    CATCH_ALL: 'bg-yellow-100 text-yellow-800',
    INVALID: 'bg-rose-100 text-rose-800',
    UNKNOWN: 'bg-slate-100 text-slate-700',
  };
  return (
    <span className={`inline-flex items-center px-2 py-0.5 rounded text-[11px] font-semibold ${styles[s] || styles.UNKNOWN}`}>
      {s || 'UNKNOWN'}
    </span>
  );
}

function scoreBadge(score) {
  const n = Number(score || 0);
  const cls =
    n >= 75
      ? 'bg-emerald-600 text-white'
      : n >= 50
      ? 'bg-sky-600 text-white'
      : 'bg-slate-500 text-white';
  return (
    <span className={`inline-flex items-center justify-center min-w-[38px] px-2 py-0.5 rounded-md text-xs font-bold ${cls}`}>
      {n}
    </span>
  );
}

export default function LeadFinder() {
  const [activeTab, setActiveTab] = useState('builder');
  const [icps, setIcps] = useState([]);
  const [selectedIcpId, setSelectedIcpId] = useState(null);
  const [form, setForm] = useState(EMPTY_FORM);
  const [seedDomainsText, setSeedDomainsText] = useState('');
  const [targetLimit, setTargetLimit] = useState(25);
  const [queryPreview, setQueryPreview] = useState([]);

  const [jobs, setJobs] = useState([]);
  const [providers, setProviders] = useState([]);
  const [lfConfig, setLfConfig] = useState(null);
  const [leadsData, setLeadsData] = useState({ total: 0, items: [] });
  const [campaigns, setCampaigns] = useState([]);

  const [filters, setFilters] = useState({
    q: '',
    min_score: 0,
    classification: '',
    status: '',
    role_category: '',
    exclude_role_based: false,
    exclude_free_providers: false,
    include_unemailed: true,
    sort: 'score_desc',
  });

  const [selectedRows, setSelectedRows] = useState({});
  const [evidenceCompanyId, setEvidenceCompanyId] = useState(null);
  const [evidenceDetail, setEvidenceDetail] = useState(null);
  const [editPerson, setEditPerson] = useState({ id: null, full_name: '', title_raw: '' });

  const [importModalOpen, setImportModalOpen] = useState(false);
  const [importOptions, setImportOptions] = useState({
    campaign_id: '',
    include_inferred: false,
    include_role_based: true,
    skip_duplicates: true,
  });
  const [importResult, setImportResult] = useState(null);

  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [banner, setBanner] = useState(null);

  const showBanner = (type, text) => {
    setBanner({ type, text });
  };

  const buildIcpPayload = useCallback(
    () => ({
      name: form.name.trim() || 'Untitled ICP',
      description: form.description.trim() || null,
      industries: splitCsvTags(form.industriesText),
      sub_industries: splitCsvTags(form.subIndustriesText),
      countries: splitCsvTags(form.countriesText),
      states: splitCsvTags(form.statesText),
      cities: splitCsvTags(form.citiesText),
      company_size_min: form.companySizeMin ? Number(form.companySizeMin) : null,
      company_size_max: form.companySizeMax ? Number(form.companySizeMax) : null,
      company_types: splitCsvTags(form.companyTypesText),
      keywords: splitCsvTags(form.keywordsText),
      excluded_keywords: splitCsvTags(form.excludedKeywordsText),
      target_designations: form.target_designations,
      require_website: Boolean(form.require_website),
      require_public_email: Boolean(form.require_public_email),
      allow_inferred_email: Boolean(form.allow_inferred_email),
      exclude_free_emails: Boolean(form.exclude_free_emails),
      exclude_role_based_emails: Boolean(form.exclude_role_based_emails),
      source_mode: form.source_mode || 'free',
    }),
    [form]
  );

  const loadFormFromIcp = (icp) => {
    if (!icp) {
      setSelectedIcpId(null);
      setForm(EMPTY_FORM);
      setQueryPreview([]);
      return;
    }
    setSelectedIcpId(icp.id);
    setForm({
      name: icp.name || '',
      description: icp.description || '',
      industriesText: joinCsvTags(icp.industries),
      subIndustriesText: joinCsvTags(icp.sub_industries),
      countriesText: joinCsvTags(icp.countries),
      statesText: joinCsvTags(icp.states),
      citiesText: joinCsvTags(icp.cities),
      companySizeMin: icp.company_size_min ?? '',
      companySizeMax: icp.company_size_max ?? '',
      companyTypesText: joinCsvTags(icp.company_types),
      keywordsText: joinCsvTags(icp.keywords),
      excludedKeywordsText: joinCsvTags(icp.excluded_keywords),
      target_designations: icp.target_designations?.length
        ? icp.target_designations
        : ['founder', 'co_founder', 'ceo', 'executive'],
      require_website: Boolean(icp.require_website),
      require_public_email: Boolean(icp.require_public_email),
      allow_inferred_email: Boolean(icp.allow_inferred_email),
      exclude_free_emails: Boolean(icp.exclude_free_emails),
      exclude_role_based_emails: Boolean(icp.exclude_role_based_emails),
      source_mode: icp.source_mode || 'free',
    });
    setQueryPreview(icp.generated_queries || []);
  };

  const refreshAll = useCallback(async () => {
    try {
      const [icpRes, jobsRes, provRes, campsRes, cfgRes] = await Promise.all([
        api.get('/lead-finder/icps'),
        api.get('/lead-finder/jobs'),
        api.get('/lead-finder/providers'),
        api.get('/campaigns'),
        api.get('/lead-finder/config').catch(() => null),
      ]);
      setIcps(icpRes || []);
      setJobs(jobsRes || []);
      setProviders(provRes || []);
      setCampaigns(Array.isArray(campsRes) ? campsRes : campsRes?.items || []);
      if (cfgRes) setLfConfig(cfgRes);
    } catch (err) {
      showBanner('error', err?.message || 'Unable to load Lead Finder data');
    } finally {
      setLoading(false);
    }
  }, []);

  const refreshLeads = useCallback(async () => {
    const params = new URLSearchParams();
    if (filters.q) params.set('q', filters.q);
    if (filters.min_score > 0) params.set('min_score', String(filters.min_score));
    if (filters.classification) params.set('classification', filters.classification);
    if (filters.status) params.set('status', filters.status);
    if (filters.role_category) params.set('role_category', filters.role_category);
    if (filters.exclude_role_based) params.set('exclude_role_based', 'true');
    if (filters.exclude_free_providers) params.set('exclude_free_providers', 'true');
    params.set('include_unemailed', filters.include_unemailed ? 'true' : 'false');
    params.set('sort', filters.sort || 'score_desc');
    try {
      const res = await api.get(`/lead-finder/leads?${params.toString()}`);
      setLeadsData(res || { total: 0, items: [] });
    } catch (err) {
      showBanner('error', err?.message || 'Failed to load discovered leads');
    }
  }, [filters]);

  useEffect(() => {
    refreshAll();
  }, [refreshAll]);

  useEffect(() => {
    refreshLeads();
  }, [refreshLeads]);

  // Close drawer/modal on Escape key
  useEffect(() => {
    if (evidenceCompanyId === null && !importModalOpen) return undefined;
    const onKeyDown = (e) => {
      if (e.key === 'Escape') {
        if (importModalOpen) setImportModalOpen(false);
        else {
          setEvidenceCompanyId(null);
          setEvidenceDetail(null);
        }
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [evidenceCompanyId, importModalOpen]);

  // Poll running jobs automatically
  const hasRunningJob = useMemo(
    () => jobs.some((j) => j.status === 'queued' || j.status === 'running'),
    [jobs]
  );

  useEffect(() => {
    if (!hasRunningJob) return undefined;
    const id = setInterval(() => {
      refreshAll();
      refreshLeads();
    }, 3000);
    return () => clearInterval(id);
  }, [hasRunningJob, refreshAll, refreshLeads]);

  const handlePreviewQueries = async () => {
    try {
      const res = await api.post('/lead-finder/icps/preview-queries', buildIcpPayload());
      setQueryPreview(res?.search_queries || []);
    } catch (err) {
      showBanner('error', err?.message || 'Query preview failed');
    }
  };

  const handleSaveIcp = async () => {
    if (!form.name.trim()) {
      showBanner('error', 'Please enter an ICP profile name.');
      return null;
    }
    setSaving(true);
    try {
      const payload = buildIcpPayload();
      const saved = selectedIcpId
        ? await api.put(`/lead-finder/icps/${selectedIcpId}`, payload)
        : await api.post('/lead-finder/icps', payload);
      await refreshAll();
      loadFormFromIcp(saved);
      showBanner('success', `Saved ICP profile "${saved.name}".`);
      return saved;
    } catch (err) {
      showBanner('error', err?.message || 'Could not save ICP profile');
      return null;
    } finally {
      setSaving(false);
    }
  };

  const handleDuplicateIcp = async (id) => {
    try {
      const dup = await api.post(`/lead-finder/icps/${id}/duplicate`, {});
      await refreshAll();
      loadFormFromIcp(dup);
      showBanner('success', `Duplicated ICP "${dup.name}".`);
    } catch (err) {
      showBanner('error', err?.message || 'Could not duplicate ICP');
    }
  };

  const handleDeleteIcp = async (id) => {
    try {
      await api.del(`/lead-finder/icps/${id}`);
      if (selectedIcpId === id) {
        loadFormFromIcp(null);
      }
      await refreshAll();
      showBanner('success', 'ICP profile deleted.');
    } catch (err) {
      showBanner('error', err?.message || 'Could not delete ICP');
    }
  };

  const handleStartDiscovery = async () => {
    setSaving(true);
    try {
      let icpId = selectedIcpId;
      if (!icpId && form.name.trim()) {
        const created = await api.post('/lead-finder/icps', buildIcpPayload());
        icpId = created.id;
        setSelectedIcpId(created.id);
      }
      const seeds = seedDomainsText
        .split(/[\n,]+/)
        .map((s) => s.trim())
        .filter(Boolean);

      const job = await api.post('/lead-finder/jobs', {
        icp_profile_id: icpId,
        source_mode: form.source_mode || 'free',
        target_company_limit: Number(targetLimit || 25),
        seed_domains: seeds,
        run_immediately: true,
      });
      await refreshAll();
      setActiveTab('dashboard');
      showBanner('success', `Discovery job #${job.id} started cleanly.`);
    } catch (err) {
      showBanner('error', err?.message || 'Could not start discovery job');
    } finally {
      setSaving(false);
    }
  };

  const handleCancelJob = async (jobId) => {
    try {
      await api.post(`/lead-finder/jobs/${jobId}/cancel`, {});
      await refreshAll();
    } catch (err) {
      showBanner('error', err?.message || 'Failed to cancel job');
    }
  };

  const handleResumeJob = async (jobId) => {
    try {
      await api.post(`/lead-finder/jobs/${jobId}/resume`, {});
      await refreshAll();
    } catch (err) {
      showBanner('error', err?.message || 'Failed to resume job');
    }
  };

  const handleToggleProvider = async (prov) => {
    try {
      await api.patch(`/lead-finder/providers/${prov.provider_key}`, {
        is_enabled: !prov.is_enabled,
      });
      await refreshAll();
    } catch (err) {
      showBanner('error', err?.message || 'Failed to toggle provider');
    }
  };

  const openEvidenceDrawer = async (companyId) => {
    setEvidenceCompanyId(companyId);
    setEvidenceDetail(null);
    try {
      const detail = await api.get(`/lead-finder/leads/${companyId}/evidence`);
      setEvidenceDetail(detail);
    } catch (err) {
      showBanner('error', err?.message || 'Could not load provenance details');
    }
  };

  const handleCompanyStatus = async (companyId, status) => {
    try {
      await api.patch(`/lead-finder/companies/${companyId}`, { status });
      await refreshLeads();
      if (evidenceCompanyId === companyId) {
        openEvidenceDrawer(companyId);
      }
    } catch (err) {
      showBanner('error', err?.message || 'Failed to update status');
    }
  };

  const handleSavePersonEdit = async () => {
    if (!editPerson.id) return;
    try {
      await api.patch(`/lead-finder/people/${editPerson.id}`, {
        full_name: editPerson.full_name,
        title_raw: editPerson.title_raw,
      });
      setEditPerson({ id: null, full_name: '', title_raw: '' });
      await refreshLeads();
      if (evidenceCompanyId) openEvidenceDrawer(evidenceCompanyId);
    } catch (err) {
      showBanner('error', err?.message || 'Failed to save person update');
    }
  };

  const selectedList = useMemo(
    () => leadsData.items.filter((item) => selectedRows[item.row_key]),
    [leadsData.items, selectedRows]
  );

  const handleBulkStatus = async (status) => {
    const companyIds = [...new Set(selectedList.map((r) => r.company_id))];
    if (!companyIds.length) return;
    try {
      await Promise.all(
        companyIds.map((cid) => api.patch(`/lead-finder/companies/${cid}`, { status }))
      );
      setSelectedRows({});
      await refreshLeads();
      showBanner('success', `Updated ${companyIds.length} company record(s) to "${status}".`);
    } catch (err) {
      showBanner('error', err?.message || 'Bulk update failed');
    }
  };

  const handleExportCsv = async () => {
    try {
      const params = new URLSearchParams();
      if (filters.status) params.set('status', filters.status);
      if (filters.min_score > 0) params.set('min_score', String(filters.min_score));
      if (filters.classification) params.set('classification', filters.classification);
      const res = await api.download(`/lead-finder/leads/export?${params.toString()}`);
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = 'sellgym-lead-finder-export.csv';
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch (err) {
      showBanner('error', err?.message || 'CSV export failed');
    }
  };

  const handleImportToCampaign = async () => {
    if (!importOptions.campaign_id) {
      showBanner('error', 'Select a target campaign first.');
      return;
    }
    const personIds = [...new Set(selectedList.map((r) => r.person_id).filter(Boolean))];
    const companyIds = [...new Set(selectedList.filter((r) => !r.person_id).map((r) => r.company_id))];
    try {
      const res = await api.post('/lead-finder/leads/import-to-campaign', {
        campaign_id: Number(importOptions.campaign_id),
        person_ids: personIds,
        company_ids: companyIds,
        include_inferred: Boolean(importOptions.include_inferred),
        include_role_based: Boolean(importOptions.include_role_based),
        skip_duplicates: Boolean(importOptions.skip_duplicates),
      });
      setImportResult(res);
      setSelectedRows({});
      await refreshLeads();
    } catch (err) {
      showBanner('error', err?.message || 'Import to campaign failed');
    }
  };

  const toggleDesignation = (val) => {
    setForm((prev) => {
      const exists = prev.target_designations.includes(val);
      return {
        ...prev,
        target_designations: exists
          ? prev.target_designations.filter((d) => d !== val)
          : [...prev.target_designations, val],
      };
    });
  };

  const jobStatusStyle = (status) => {
    const s = (status || '').toLowerCase();
    if (s === 'running') return 'bg-sky-100 text-sky-800 border border-sky-200';
    if (s === 'queued') return 'bg-amber-100 text-amber-800 border border-amber-200';
    if (s === 'completed') return 'bg-emerald-100 text-emerald-800 border border-emerald-200';
    if (s === 'failed') return 'bg-rose-100 text-rose-800 border border-rose-200';
    if (s === 'cancelled' || s === 'paused') return 'bg-slate-200 text-slate-700 border border-slate-300';
    return 'bg-slate-100 text-slate-700 border border-slate-200';
  };

  const getProviderKeyHint = (providerKey) => {
    if (!lfConfig?.optional_providers_configured) return null;
    if (providerKey === 'brave_search' && !lfConfig.optional_providers_configured.brave_search) {
      return 'BRAVE_SEARCH_API_KEY';
    }
    if (providerKey === 'serper_search' && !lfConfig.optional_providers_configured.serper_search) {
      return 'SERPER_API_KEY';
    }
    return null;
  };

  const allVisibleSelected =
    leadsData.items.length > 0 &&
    leadsData.items.every((r) => Boolean(selectedRows[r.row_key]));

  const toggleSelectAll = (checked) => {
    const next = {};
    if (checked) {
      leadsData.items.forEach((r) => {
        next[r.row_key] = true;
      });
    }
    setSelectedRows(next);
  };

  if (loading) {
    return (
      <div className="min-h-0 flex-1 overflow-y-auto overflow-x-hidden w-full">
        <div className="p-4 sm:p-6 lg:p-8 pb-24 sm:pb-12 max-w-7xl mx-auto space-y-6">
          <div className="animate-pulse h-36 rounded-2xl bg-slate-200" />
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
            <div className="lg:col-span-4 animate-pulse h-56 rounded-xl bg-slate-200" />
            <div className="lg:col-span-8 animate-pulse h-96 rounded-xl bg-slate-100" />
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="min-h-0 flex-1 overflow-y-auto overflow-x-hidden w-full">
      <div className="p-4 sm:p-6 lg:p-8 pb-24 sm:pb-12 max-w-7xl mx-auto space-y-5 sm:space-y-6">
        {/* Header */}
        <div className="rounded-2xl bg-gradient-to-r from-[#0F1F44] via-[#172F66] to-[#102652] text-white p-5 sm:p-6 shadow-sm">
          <div className="flex flex-col xl:flex-row xl:items-center xl:justify-between gap-4">
            <div className="min-w-0">
              <div className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-emerald-500/20 text-emerald-300 text-[11px] sm:text-xs font-semibold mb-2">
                <RiSearchEyeLine size={14} className="shrink-0" />
                <span className="truncate">ADMIN-ONLY · ICP-TO-LEAD DISCOVERY ENGINE</span>
              </div>
              <h1 className="text-2xl sm:text-3xl font-bold tracking-tight">Lead Finder</h1>
              <p className="text-slate-300 text-xs sm:text-sm mt-1.5 max-w-2xl leading-relaxed">
                Discover matching companies, extract verified decision-makers from public sources, inspect exact evidence &amp; MX quality, and import clean leads into sellGym campaigns with zero mandatory paid data subscriptions.
              </p>
            </div>
            <div
              role="tablist"
              aria-label="Lead Finder steps"
              className="grid grid-cols-1 sm:grid-cols-3 xl:flex xl:flex-nowrap gap-2 shrink-0"
            >
              <button
                type="button"
                role="tab"
                aria-selected={activeTab === 'builder'}
                onClick={() => setActiveTab('builder')}
                className={`justify-center px-3.5 py-2.5 rounded-xl text-xs sm:text-sm font-semibold transition whitespace-nowrap ${
                  activeTab === 'builder'
                    ? 'bg-emerald-500 text-white shadow-sm'
                    : 'bg-white/10 text-slate-200 hover:bg-white/20'
                }`}
              >
                1. ICP Builder
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={activeTab === 'dashboard'}
                onClick={() => setActiveTab('dashboard')}
                className={`justify-center gap-1.5 px-3.5 py-2.5 rounded-xl text-xs sm:text-sm font-semibold transition whitespace-nowrap ${
                  activeTab === 'dashboard'
                    ? 'bg-emerald-500 text-white shadow-sm'
                    : 'bg-white/10 text-slate-200 hover:bg-white/20'
                }`}
              >
                {hasRunningJob && (
                  <span className="relative flex h-2 w-2 shrink-0">
                    <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-emerald-300 opacity-75" />
                    <span className="relative inline-flex h-2 w-2 rounded-full bg-emerald-200" />
                  </span>
                )}
                <span>2. Jobs &amp; Providers ({jobs.length})</span>
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={activeTab === 'results'}
                onClick={() => {
                  setActiveTab('results');
                  refreshLeads();
                }}
                className={`justify-center px-3.5 py-2.5 rounded-xl text-xs sm:text-sm font-semibold transition whitespace-nowrap ${
                  activeTab === 'results'
                    ? 'bg-emerald-500 text-white shadow-sm'
                    : 'bg-white/10 text-slate-200 hover:bg-white/20'
                }`}
              >
                3. Discovered Leads ({leadsData.total})
              </button>
            </div>
          </div>
        </div>

        {banner && (
          <div
            role="status"
            className={`flex items-start sm:items-center justify-between gap-3 px-4 py-3 rounded-xl border text-sm ${
              banner.type === 'error'
                ? 'bg-rose-50 border-rose-200 text-rose-800'
                : 'bg-emerald-50 border-emerald-200 text-emerald-900'
            }`}
          >
            <span className="min-w-0 break-words flex items-start gap-2">
              {banner.type === 'error' ? (
                <RiAlertLine size={17} className="shrink-0 mt-0.5" />
              ) : (
                <RiCheckDoubleLine size={17} className="shrink-0 mt-0.5" />
              )}
              <span>{banner.text}</span>
            </span>
            <button
              type="button"
              onClick={() => setBanner(null)}
              aria-label="Dismiss notification"
              className="p-1 shrink-0 rounded hover:opacity-70"
            >
              <RiCloseLine size={16} />
            </button>
          </div>
        )}

      {/* TAB 1: ICP BUILDER */}
      {activeTab === 'builder' && (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 sm:gap-6 items-start">
          {/* Saved ICPs sidebar */}
          <div className="lg:col-span-4 space-y-4 lg:sticky lg:top-4 min-w-0">
            <div className="bg-white rounded-xl border border-slate-200 p-4 sm:p-5 shadow-sm">
              <div className="flex items-center justify-between gap-2 mb-3">
                <h2 className="font-semibold text-slate-900 text-sm sm:text-base">Saved ICP Profiles</h2>
                <button
                  type="button"
                  onClick={() => loadFormFromIcp(null)}
                  className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-emerald-50 text-xs font-semibold text-emerald-700 hover:bg-emerald-100 shrink-0"
                >
                  <RiAddLine size={15} /> New ICP
                </button>
              </div>
              {icps.length === 0 ? (
                <p className="text-xs text-slate-500 py-3 leading-relaxed">
                  No saved ICP profiles yet. Fill in target filters {''}
                  <span className="hidden lg:inline">on the right</span>
                  <span className="lg:hidden">below</span> to save or launch discovery.
                </p>
              ) : (
                <div className="space-y-2 max-h-72 lg:max-h-96 overflow-y-auto pr-1">
                  {icps.map((icp) => (
                    <div
                      key={icp.id}
                      className={`p-3 rounded-lg border transition cursor-pointer ${
                        selectedIcpId === icp.id
                          ? 'border-emerald-500 bg-emerald-50/50'
                          : 'border-slate-200 hover:border-slate-300'
                      }`}
                      onClick={() => loadFormFromIcp(icp)}
                    >
                      <div className="flex items-start justify-between gap-2 min-w-0">
                        <div className="min-w-0">
                          <div className="text-sm font-semibold text-slate-900 truncate">{icp.name}</div>
                          <div className="text-xs text-slate-500 mt-0.5 truncate">
                            {[...(icp.industries || []), ...(icp.countries || [])].slice(0, 3).join(' · ') || 'Custom ICP'}
                          </div>
                        </div>
                        <div className="flex items-center gap-1 shrink-0" onClick={(e) => e.stopPropagation()}>
                          <button
                            type="button"
                            title="Duplicate ICP"
                            aria-label="Duplicate ICP"
                            onClick={() => handleDuplicateIcp(icp.id)}
                            className="p-1.5 rounded text-slate-500 hover:text-slate-800 hover:bg-slate-100"
                          >
                            <RiFileCopyLine size={14} />
                          </button>
                          <button
                            type="button"
                            title="Delete ICP"
                            aria-label="Delete ICP"
                            onClick={() => handleDeleteIcp(icp.id)}
                            className="p-1.5 rounded text-slate-400 hover:text-rose-600 hover:bg-rose-50"
                          >
                            <RiDeleteBinLine size={14} />
                          </button>
                        </div>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* Generated Queries Preview */}
            <div className="bg-white rounded-xl border border-slate-200 p-4 sm:p-5 shadow-sm space-y-3">
              <div className="flex items-center justify-between gap-2">
                <h3 className="text-sm font-semibold text-slate-900">Generated Search Queries</h3>
                <button
                  type="button"
                  onClick={handlePreviewQueries}
                  className="text-xs font-semibold text-sky-700 hover:underline shrink-0"
                >
                  Refresh Preview
                </button>
              </div>
              {queryPreview.length === 0 ? (
                <p className="text-xs text-slate-500 leading-relaxed">
                  Click &ldquo;Refresh Preview&rdquo; to inspect the dynamic queries built from your ICP filters.
                </p>
              ) : (
                <div className="flex flex-wrap gap-1.5 max-h-48 overflow-y-auto pr-1">
                  {queryPreview.map((q) => (
                    <span
                      key={q}
                      className="px-2 py-1 rounded bg-slate-100 text-slate-700 text-xs font-mono break-all"
                    >
                      {q}
                    </span>
                  ))}
                </div>
              )}
            </div>
          </div>

          {/* ICP Form */}
          <div className="lg:col-span-8 bg-white rounded-xl border border-slate-200 p-4 sm:p-6 shadow-sm space-y-5 min-w-0">
            {/* Presets & Editing state */}
            <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 pb-3 border-b border-slate-200">
              <div className="flex flex-wrap items-center gap-2 min-w-0">
                <span className="text-xs font-semibold text-slate-600 shrink-0">Quick Presets:</span>
                <button
                  type="button"
                  onClick={() => {
                    setSelectedIcpId(null);
                    setForm({
                      ...EMPTY_FORM,
                      name: 'India SaaS & Digital Agency Founders',
                      industriesText: 'B2B SaaS, Software, Digital Agency',
                      countriesText: 'India',
                      keywordsText: 'SaaS, cloud, marketing agency, automation',
                      target_designations: ['founder', 'co_founder', 'executive', 'manager'],
                    });
                  }}
                  className="px-3 py-1.5 rounded-lg bg-slate-100 hover:bg-slate-200 border border-slate-200 text-xs font-medium text-slate-700 transition"
                >
                  India: SaaS &amp; Agencies
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setSelectedIcpId(null);
                    setForm({
                      ...EMPTY_FORM,
                      name: 'US Manufacturing & Pharma Decision-Makers',
                      industriesText: 'Manufacturing, Pharmaceutical, Industrial',
                      countriesText: 'United States',
                      keywordsText: 'plant, operations, pharma, manufacturing',
                      target_designations: ['founder', 'ceo', 'director', 'manager'],
                    });
                  }}
                  className="px-3 py-1.5 rounded-lg bg-slate-100 hover:bg-slate-200 border border-slate-200 text-xs font-medium text-slate-700 transition"
                >
                  USA: Manufacturing &amp; Pharma
                </button>
              </div>
              {selectedIcpId && (
                <div className="flex items-center gap-2 text-xs shrink-0">
                  <span className="px-2 py-0.5 rounded-full bg-emerald-50 border border-emerald-200 text-emerald-800 font-medium truncate max-w-[180px]">
                    Editing saved ICP
                  </span>
                  <button
                    type="button"
                    onClick={() => loadFormFromIcp(null)}
                    className="text-slate-500 hover:text-slate-800 underline"
                  >
                    Clear
                  </button>
                </div>
              )}
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              <div className="min-w-0">
                <label className="block text-xs font-semibold text-slate-700 mb-1.5">ICP Profile Name *</label>
                <input
                  type="text"
                  value={form.name}
                  onChange={(e) => setForm({ ...form, name: e.target.value })}
                  placeholder="e.g. DACH B2B SaaS Founders"
                  className="w-full px-3 py-2 rounded-lg border border-slate-300 text-sm focus:ring-2 focus:ring-emerald-500 focus:border-emerald-500"
                />
              </div>
              <div className="min-w-0">
                <label className="block text-xs font-semibold text-slate-700 mb-1.5">Discovery Mode</label>
                <select
                  value={form.source_mode}
                  onChange={(e) => setForm({ ...form, source_mode: e.target.value })}
                  className="w-full px-3 py-2 pr-8 rounded-lg border border-slate-300 text-sm focus:ring-2 focus:ring-emerald-500 focus:border-emerald-500"
                >
                  <option value="free">Free Mode (Public Sources + Crawler)</option>
                  <option value="optional_provider">Provider Mode (API Keys + AI Fallback)</option>
                </select>
                <p className="text-[11px] text-slate-500 mt-1">
                  {form.source_mode === 'free'
                    ? 'Uses Seed Domains, Wikidata, OpenStreetMap & website crawling (no API keys needed).'
                    : 'Adds configured Brave/Serper search & optional AI extractor fallback if keys are set.'}
                </p>
              </div>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              <div className="min-w-0">
                <label className="block text-xs font-semibold text-slate-700 mb-1.5">
                  Industries <span className="text-slate-400 font-normal">(comma-separated)</span>
                </label>
                <input
                  type="text"
                  value={form.industriesText}
                  onChange={(e) => setForm({ ...form, industriesText: e.target.value })}
                  placeholder="B2B SaaS, Fintech, Dental Clinics, Logistics"
                  className="w-full px-3 py-2 rounded-lg border border-slate-300 text-sm"
                />
              </div>
              <div>
                <label className="block text-xs font-semibold text-slate-700 mb-1">Sub-Industries</label>
                <input
                  type="text"
                  value={form.subIndustriesText}
                  onChange={(e) => setForm({ ...form, subIndustriesText: e.target.value })}
                  placeholder="HR Tech, ERP, Cold Chain"
                  className="w-full px-3 py-2 rounded-lg border border-slate-300 text-sm"
                />
              </div>
              <div className="min-w-0">
                <label className="block text-xs font-semibold text-slate-700 mb-1.5">Countries</label>
                <input
                  type="text"
                  value={form.countriesText}
                  onChange={(e) => setForm({ ...form, countriesText: e.target.value })}
                  placeholder="United States, India, Germany"
                  className="w-full px-3 py-2 rounded-lg border border-slate-300 text-sm"
                />
              </div>
              <div className="min-w-0">
                <label className="block text-xs font-semibold text-slate-700 mb-1.5">States / Regions</label>
                <input
                  type="text"
                  value={form.statesText}
                  onChange={(e) => setForm({ ...form, statesText: e.target.value })}
                  placeholder="Texas, Karnataka, Bavaria"
                  className="w-full px-3 py-2 rounded-lg border border-slate-300 text-sm"
                />
              </div>
              <div className="min-w-0 sm:col-span-2">
                <label className="block text-xs font-semibold text-slate-700 mb-1.5">Cities</label>
                <input
                  type="text"
                  value={form.citiesText}
                  onChange={(e) => setForm({ ...form, citiesText: e.target.value })}
                  placeholder="Austin, Bengaluru, Berlin"
                  className="w-full px-3 py-2 rounded-lg border border-slate-300 text-sm"
                />
              </div>
              <div>
                <label className="block text-xs font-semibold text-slate-700 mb-1">Keywords / Product Terms</label>
                <input
                  type="text"
                  value={form.keywordsText}
                  onChange={(e) => setForm({ ...form, keywordsText: e.target.value })}
                  placeholder="workflow automation, compliance, API"
                  className="w-full px-3 py-2 rounded-lg border border-slate-300 text-sm"
                />
              </div>
              <div>
                <label className="block text-xs font-semibold text-slate-700 mb-1">Excluded Keywords</label>
                <input
                  type="text"
                  value={form.excludedKeywordsText}
                  onChange={(e) => setForm({ ...form, excludedKeywordsText: e.target.value })}
                  placeholder="gambling, agency, staffing"
                  className="w-full px-3 py-2 rounded-lg border border-slate-300 text-sm"
                />
              </div>
              <div className="min-w-0">
                <label className="block text-xs font-semibold text-slate-700 mb-1.5">Company Size (Employees)</label>
                <div className="flex items-center gap-2 min-w-0">
                  <input
                    type="number"
                    min="1"
                    placeholder="Min"
                    value={form.companySizeMin}
                    onChange={(e) => setForm({ ...form, companySizeMin: e.target.value })}
                    className="w-full min-w-0 px-3 py-2 rounded-lg border border-slate-300 text-sm"
                  />
                  <span className="text-slate-400 text-xs shrink-0">to</span>
                  <input
                    type="number"
                    min="1"
                    placeholder="Max"
                    value={form.companySizeMax}
                    onChange={(e) => setForm({ ...form, companySizeMax: e.target.value })}
                    className="w-full min-w-0 px-3 py-2 rounded-lg border border-slate-300 text-sm"
                  />
                </div>
              </div>
              <div>
                <label className="block text-xs font-semibold text-slate-700 mb-1">Company Types</label>
                <input
                  type="text"
                  value={form.companyTypesText}
                  onChange={(e) => setForm({ ...form, companyTypesText: e.target.value })}
                  placeholder="SaaS, Agency, Manufacturer, Clinic"
                  className="w-full px-3 py-2 rounded-lg border border-slate-300 text-sm"
                />
              </div>
            </div>

            {/* Designations */}
            <div className="border-t border-slate-200 pt-4">
              <div className="flex flex-wrap items-center justify-between gap-2 mb-2">
                <label className="text-xs font-semibold text-slate-700">Target Decision-Maker Designations</label>
                <div className="flex flex-wrap gap-1.5">
                  {Object.entries(PRESET_MAP).map(([key, roles]) => (
                    <button
                      key={key}
                      type="button"
                      onClick={() => setForm({ ...form, target_designations: roles })}
                      className="px-2 py-0.5 rounded bg-slate-100 hover:bg-slate-200 text-slate-700 text-[11px] font-medium"
                    >
                      {key.replaceAll('_', ' ')}
                    </button>
                  ))}
                </div>
              </div>
              <div className="flex flex-wrap gap-2">
                {DESIGNATION_OPTIONS.map((opt) => {
                  const active = form.target_designations.includes(opt.value);
                  return (
                    <button
                      key={opt.value}
                      type="button"
                      onClick={() => toggleDesignation(opt.value)}
                      className={`px-3 py-1.5 rounded-lg text-xs font-medium border transition ${
                        active
                          ? 'bg-emerald-50 border-emerald-500 text-emerald-800'
                          : 'bg-white border-slate-200 text-slate-600 hover:border-slate-300'
                      }`}
                    >
                      {opt.label}
                    </button>
                  );
                })}
              </div>
            </div>

            {/* Quality Controls */}
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5 border-t border-slate-200 pt-4 text-xs">
              <label className="flex items-start gap-2.5 p-2.5 rounded-lg border border-slate-200 hover:bg-slate-50 cursor-pointer text-slate-700">
                <input
                  type="checkbox"
                  className="mt-0.5 shrink-0 rounded"
                  checked={form.require_public_email}
                  onChange={(e) => setForm({ ...form, require_public_email: e.target.checked })}
                />
                <span>Prefer publicly published emails first</span>
              </label>
              <label className="flex items-start gap-2.5 p-2.5 rounded-lg border border-slate-200 hover:bg-slate-50 cursor-pointer text-slate-700">
                <input
                  type="checkbox"
                  className="mt-0.5 shrink-0 rounded"
                  checked={form.allow_inferred_email}
                  onChange={(e) => setForm({ ...form, allow_inferred_email: e.target.checked })}
                />
                <span>Allow pattern-inferred emails (labeled INFERRED)</span>
              </label>
              <label className="flex items-start gap-2.5 p-2.5 rounded-lg border border-slate-200 hover:bg-slate-50 cursor-pointer text-slate-700">
                <input
                  type="checkbox"
                  className="mt-0.5 shrink-0 rounded"
                  checked={form.exclude_free_emails}
                  onChange={(e) => setForm({ ...form, exclude_free_emails: e.target.checked })}
                />
                <span>Exclude free webmail (gmail, yahoo, etc.)</span>
              </label>
              <label className="flex items-start gap-2.5 p-2.5 rounded-lg border border-slate-200 hover:bg-slate-50 cursor-pointer text-slate-700">
                <input
                  type="checkbox"
                  className="mt-0.5 shrink-0 rounded"
                  checked={form.exclude_role_based_emails}
                  onChange={(e) => setForm({ ...form, exclude_role_based_emails: e.target.checked })}
                />
                <span>Exclude role-based emails (info@, sales@)</span>
              </label>
            </div>

            {/* Seed Domains / Target Volume */}
            <div className="border-t border-slate-200 pt-4 space-y-3">
              <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
                <label className="text-xs font-semibold text-slate-700">
                  Optional Seed Domains / Company Websites <span className="text-slate-400 font-normal">(one per line or comma-separated)</span>
                </label>
                <div className="flex items-center gap-2 text-xs shrink-0">
                  <span className="text-slate-600 whitespace-nowrap">Target limit:</span>
                  <input
                    type="number"
                    min="1"
                    max="100"
                    value={targetLimit}
                    onChange={(e) => setTargetLimit(e.target.value)}
                    className="w-20 px-2.5 py-1.5 rounded-lg border border-slate-300 text-xs"
                  />
                </div>
              </div>
              <textarea
                rows={3}
                value={seedDomainsText}
                onChange={(e) => setSeedDomainsText(e.target.value)}
                placeholder="acme-robotics.com&#10;https://northstarclinic.org"
                className="w-full px-3 py-2 rounded-lg border border-slate-300 text-sm font-mono"
              />
            </div>

            {/* Action buttons */}
            <div className="flex flex-col-reverse sm:flex-row sm:items-center sm:justify-end gap-3 pt-3 border-t border-slate-200">
              <button
                type="button"
                onClick={handleSaveIcp}
                disabled={saving}
                className="w-full sm:w-auto px-4 py-2.5 rounded-lg border border-slate-300 text-slate-700 text-sm font-medium hover:bg-slate-50 disabled:opacity-60"
              >
                {saving ? 'Saving...' : 'Save ICP Profile'}
              </button>
              <button
                type="button"
                onClick={handleStartDiscovery}
                disabled={saving}
                className="w-full sm:w-auto inline-flex items-center justify-center gap-2 px-5 py-2.5 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white text-sm font-semibold shadow-sm disabled:opacity-60"
              >
                <RiPlayLine size={16} /> Start Discovery Run
              </button>
            </div>
          </div>
        </div>
      )}

      {/* TAB 2: DISCOVERY DASHBOARD & PROVIDERS */}
      {activeTab === 'dashboard' && (
        <div className="space-y-6">
          {/* Providers */}
          <div className="bg-white rounded-xl border border-slate-200 p-4 sm:p-5 shadow-sm">
            <div className="flex flex-wrap items-center justify-between gap-2 mb-4">
              <h2 className="font-semibold text-slate-900">Discovery Sources &amp; Quota Budget</h2>
              <span className="text-xs text-slate-500">
                Free sources work out of the box with zero API keys
              </span>
            </div>
            <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
              {providers.map((prov) => {
                const keyHint = getProviderKeyHint(prov.provider_key);
                const dailyPct = prov.daily_limit ? Math.min(100, Math.round((prov.daily_used / prov.daily_limit) * 100)) : 0;
                const monthlyPct = prov.monthly_limit ? Math.min(100, Math.round((prov.monthly_used / prov.monthly_limit) * 100)) : 0;
                return (
                  <div key={prov.provider_key} className="p-4 rounded-xl border border-slate-200 bg-slate-50/50 space-y-3 min-w-0">
                    <div className="flex items-start justify-between gap-2">
                      <div className="min-w-0">
                        <div className="text-sm font-semibold text-slate-900 break-words">{prov.display_name}</div>
                        <div className="flex flex-wrap items-center gap-1.5 mt-1.5">
                          <span className={`px-2 py-0.5 rounded text-[10px] font-semibold ${
                            prov.tier === 'free' ? 'bg-emerald-100 text-emerald-800' : 'bg-indigo-100 text-indigo-800'
                          }`}>
                            {prov.tier.toUpperCase()}
                          </span>
                          <span className="text-xs text-slate-500">{prov.status}</span>
                        </div>
                      </div>
                      <button
                        type="button"
                        onClick={() => handleToggleProvider(prov)}
                        className={`px-2.5 py-1 rounded-lg text-xs font-medium border shrink-0 transition ${
                          prov.is_enabled
                            ? 'bg-emerald-600 border-emerald-600 text-white hover:bg-emerald-700'
                            : 'bg-white border-slate-300 text-slate-600 hover:bg-slate-50'
                        }`}
                      >
                        {prov.is_enabled ? 'Enabled' : 'Disabled'}
                      </button>
                    </div>

                    <div className="space-y-1.5 text-[11px] text-slate-600">
                      <div>
                        <div className="flex justify-between mb-0.5">
                          <span>Daily</span>
                          <span className="tabular-nums font-medium">{prov.daily_used} / {prov.daily_limit}</span>
                        </div>
                        <div className="h-1.5 rounded-full bg-slate-200 overflow-hidden">
                          <div className="h-full rounded-full bg-emerald-500" style={{ width: `${dailyPct}%` }} />
                        </div>
                      </div>
                      <div>
                        <div className="flex justify-between mb-0.5">
                          <span>Monthly</span>
                          <span className="tabular-nums font-medium">{prov.monthly_used} / {prov.monthly_limit}</span>
                        </div>
                        <div className="h-1.5 rounded-full bg-slate-200 overflow-hidden">
                          <div className="h-full rounded-full bg-sky-500" style={{ width: `${monthlyPct}%` }} />
                        </div>
                      </div>
                    </div>

                    {keyHint && (
                      <div className="text-[11px] text-amber-800 bg-amber-50 border border-amber-200 rounded-lg px-2.5 py-1.5">
                        Optional key not set: <code className="font-mono font-semibold">{keyHint}</code>
                      </div>
                    )}
                    {prov.last_error && (
                      <div className="text-[11px] text-rose-700 bg-rose-50 border border-rose-200 rounded-lg px-2.5 py-1.5 break-words" title={prov.last_error}>
                        {prov.last_error}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          </div>

          {/* Jobs */}
          <div className="bg-white rounded-xl border border-slate-200 p-4 sm:p-5 shadow-sm">
            <div className="flex items-center justify-between gap-2 mb-4">
              <h2 className="font-semibold text-slate-900">Discovery Runs</h2>
              <button
                type="button"
                onClick={refreshAll}
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-slate-200 text-xs font-medium text-slate-600 hover:text-slate-900 hover:bg-slate-50"
              >
                <RiRefreshLine size={15} /> Refresh
              </button>
            </div>
            {jobs.length === 0 ? (
              <p className="text-sm text-slate-500 py-8 text-center">No discovery jobs have been started yet.</p>
            ) : (
              <div className="space-y-3">
                {jobs.map((job) => (
                  <div key={job.id} className="p-4 rounded-xl border border-slate-200 space-y-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-semibold text-sm text-slate-900">Job #{job.id}</span>
                        <span className={`px-2 py-0.5 rounded-full text-[11px] font-semibold uppercase tracking-wide ${jobStatusStyle(job.status)}`}>
                          {job.status}
                        </span>
                        <span className="text-xs text-slate-500">Mode: {job.source_mode}</span>
                      </div>
                      <div className="flex flex-wrap items-center gap-2">
                        {(job.status === 'queued' || job.status === 'running') && (
                          <button
                            type="button"
                            onClick={() => handleCancelJob(job.id)}
                            className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-rose-300 text-rose-700 text-xs font-medium hover:bg-rose-50"
                          >
                            <RiStopCircleLine size={14} /> Cancel
                          </button>
                        )}
                        {(job.status === 'cancelled' || job.status === 'failed' || job.status === 'paused') && (
                          <button
                            type="button"
                            onClick={() => handleResumeJob(job.id)}
                            className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-emerald-300 text-emerald-700 text-xs font-medium hover:bg-emerald-50"
                          >
                            <RiPlayLine size={14} /> Resume
                          </button>
                        )}
                        <button
                          type="button"
                          onClick={() => {
                            setActiveTab('results');
                            refreshLeads();
                          }}
                          className="text-xs font-semibold text-emerald-700 hover:underline"
                        >
                          View Leads →
                        </button>
                      </div>
                    </div>

                    {job.error_message && (
                      <div className="text-xs text-rose-700 bg-rose-50 border border-rose-200 rounded-lg px-3 py-2 break-words">
                        {job.error_message}
                      </div>
                    )}

                    <div className="grid grid-cols-2 sm:grid-cols-4 xl:grid-cols-8 gap-2 text-center">
                      {[
                        ['Companies', job.companies_found],
                        ['Crawled', job.websites_crawled],
                        ['People', job.people_extracted],
                        ['Emails', job.emails_found],
                        ['Published', job.published_count],
                        ['Inferred', job.inferred_count],
                        ['AI Calls', job.ai_calls_used],
                        ['Failed', job.failed_domains],
                      ].map(([label, val]) => (
                        <div key={label} className="p-2 rounded-lg bg-slate-50 border border-slate-100">
                          <div className="text-base font-bold text-slate-900 tabular-nums">{val}</div>
                          <div className="text-[11px] text-slate-500">{label}</div>
                        </div>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}

      {/* TAB 3: LEAD RESULTS */}
      {activeTab === 'results' && (
        <div className="space-y-4">
          {/* Filter Bar */}
          <div className="bg-white rounded-xl border border-slate-200 p-4 shadow-sm space-y-3">
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-6 gap-3">
              <input
                type="text"
                placeholder="Search company, domain, person, email..."
                value={filters.q}
                onChange={(e) => setFilters({ ...filters, q: e.target.value })}
                className="lg:col-span-2 px-3 py-2 rounded-lg border border-slate-300 text-sm"
              />
              <select
                value={filters.classification}
                onChange={(e) => setFilters({ ...filters, classification: e.target.value })}
                className="px-3 py-2 rounded-lg border border-slate-300 text-sm"
              >
                <option value="">All Email Types</option>
                <option value="PUBLISHED">Published Only</option>
                <option value="INFERRED">Inferred Only</option>
              </select>
              <select
                value={filters.role_category}
                onChange={(e) => setFilters({ ...filters, role_category: e.target.value })}
                className="px-3 py-2 rounded-lg border border-slate-300 text-sm"
              >
                <option value="">All Designations</option>
                {DESIGNATION_OPTIONS.map((o) => (
                  <option key={o.value} value={o.value}>
                    {o.label}
                  </option>
                ))}
              </select>
              <select
                value={filters.status}
                onChange={(e) => setFilters({ ...filters, status: e.target.value })}
                className="px-3 py-2 rounded-lg border border-slate-300 text-sm"
              >
                <option value="">All Statuses</option>
                <option value="new">New</option>
                <option value="saved">Saved</option>
                <option value="imported">Imported</option>
                <option value="excluded">Excluded</option>
              </select>
              <div className="flex items-center gap-2">
                <label className="text-xs text-slate-600 whitespace-nowrap">Min Score:</label>
                <input
                  type="number"
                  min="0"
                  max="100"
                  value={filters.min_score}
                  onChange={(e) => setFilters({ ...filters, min_score: Number(e.target.value || 0) })}
                  className="w-full px-2.5 py-2 rounded-lg border border-slate-300 text-sm"
                />
              </div>
            </div>

            <div className="flex flex-wrap items-center justify-between gap-3 pt-1 text-xs">
              <div className="flex flex-wrap items-center gap-4 text-slate-700">
                <label className="flex items-center gap-1.5">
                  <input
                    type="checkbox"
                    checked={filters.exclude_role_based}
                    onChange={(e) => setFilters({ ...filters, exclude_role_based: e.target.checked })}
                  />
                  Hide role-based emails
                </label>
                <label className="flex items-center gap-1.5">
                  <input
                    type="checkbox"
                    checked={filters.exclude_free_providers}
                    onChange={(e) => setFilters({ ...filters, exclude_free_providers: e.target.checked })}
                  />
                  Hide free webmail
                </label>
                <label className="flex items-center gap-1.5">
                  <input
                    type="checkbox"
                    checked={filters.include_unemailed}
                    onChange={(e) => setFilters({ ...filters, include_unemailed: e.target.checked })}
                  />
                  Show companies without email
                </label>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                {selectedList.length > 0 && (
                  <>
                    <button
                      type="button"
                      onClick={() => handleBulkStatus('saved')}
                      className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg border border-emerald-300 text-emerald-700 font-medium hover:bg-emerald-50"
                    >
                      <RiBookmarkLine size={14} /> Save ({selectedList.length})
                    </button>
                    <button
                      type="button"
                      onClick={() => handleBulkStatus('excluded')}
                      className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg border border-slate-300 text-slate-700 font-medium hover:bg-slate-50"
                    >
                      <RiEyeOffLine size={14} /> Exclude
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setImportResult(null);
                        setImportModalOpen(true);
                      }}
                      className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white font-semibold"
                    >
                      <RiSendPlaneLine size={14} /> Import to Campaign ({selectedList.length})
                    </button>
                  </>
                )}
                <button
                  type="button"
                  onClick={handleExportCsv}
                  className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg border border-slate-300 text-slate-700 font-medium hover:bg-slate-50"
                >
                  <RiDownload2Line size={14} /> Export CSV
                </button>
              </div>
            </div>
          </div>

          {/* Country & Verification Breakdown */}
          {leadsData.summary &&
            (Object.keys(leadsData.summary.country_distribution || {}).length > 0 ||
              Object.keys(leadsData.summary.verification_breakdown || {}).length > 0) && (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              <div className="bg-white rounded-xl border border-slate-200 p-3.5 shadow-sm">
                <div className="text-xs font-semibold text-slate-700 mb-2">Country Distribution</div>
                <div className="flex flex-wrap gap-1.5">
                  {Object.entries(leadsData.summary.country_distribution || {}).map(([k, v]) => (
                    <span key={k} className="px-2 py-0.5 rounded bg-slate-100 text-slate-700 text-xs">
                      {k}: <strong>{v}</strong>
                    </span>
                  ))}
                </div>
              </div>
              <div className="bg-white rounded-xl border border-slate-200 p-3.5 shadow-sm">
                <div className="text-xs font-semibold text-slate-700 mb-2">Email Verification Breakdown</div>
                <div className="flex flex-wrap gap-1.5">
                  {Object.entries(leadsData.summary.verification_breakdown || {}).map(([k, v]) => (
                    <span key={k} className="px-2 py-0.5 rounded bg-slate-100 text-slate-700 text-xs">
                      {k}: <strong>{v}</strong>
                    </span>
                  ))}
                </div>
              </div>
            </div>
          )}

          {/* Mobile Card List */}
          <div className="md:hidden space-y-3">
            {leadsData.items.length > 0 && (
              <div className="flex items-center justify-between px-1 text-xs text-slate-600">
                <label className="flex items-center gap-2 font-medium">
                  <input
                    type="checkbox"
                    className="rounded"
                    checked={allVisibleSelected}
                    onChange={(e) => toggleSelectAll(e.target.checked)}
                  />
                  Select all ({leadsData.items.length})
                </label>
                {selectedList.length > 0 && (
                  <span className="font-semibold text-emerald-700">{selectedList.length} selected</span>
                )}
              </div>
            )}
            {leadsData.items.length === 0 ? (
              <div className="bg-white rounded-xl border border-slate-200 p-8 text-center text-slate-500 text-sm">
                No discovered leads match these filters yet. Start a discovery run from the ICP Builder tab.
              </div>
            ) : (
              leadsData.items.map((row) => (
                <div key={row.row_key} className="bg-white rounded-xl border border-slate-200 p-4 shadow-sm space-y-3">
                  <div className="flex items-start justify-between gap-3">
                    <div className="flex items-start gap-2.5 min-w-0">
                      <input
                        type="checkbox"
                        className="mt-1 shrink-0 rounded"
                        checked={Boolean(selectedRows[row.row_key])}
                        onChange={(e) =>
                          setSelectedRows((prev) => ({
                            ...prev,
                            [row.row_key]: e.target.checked,
                          }))
                        }
                      />
                      <div className="min-w-0">
                        <div className="font-semibold text-slate-900 break-words">{row.company_name}</div>
                        <a
                          href={row.website_url}
                          target="_blank"
                          rel="noreferrer"
                          className="inline-flex items-center gap-1 text-xs text-sky-700 hover:underline break-all"
                        >
                          <RiGlobalLine size={12} className="shrink-0" /> {row.domain}
                        </a>
                      </div>
                    </div>
                    {scoreBadge(row.total_score)}
                  </div>

                  <div className="grid grid-cols-1 gap-1.5 text-xs pt-1 border-t border-slate-100">
                    <div>
                      <span className="text-slate-500">Contact: </span>
                      <span className="font-medium text-slate-900">
                        {row.full_name || 'Company contact only'}
                      </span>
                      {row.title_raw && <span className="text-slate-500"> · {row.title_raw}</span>}
                    </div>
                    <div>
                      <span className="text-slate-500">Location: </span>
                      <span className="text-slate-800">
                        {[row.city, row.country].filter(Boolean).join(', ') || 'Unknown'}
                      </span>
                      {row.iana_timezone && (
                        <span className="text-slate-500"> · {row.iana_timezone}</span>
                      )}
                    </div>
                    {row.email ? (
                      <div className="flex flex-wrap items-center gap-1.5 pt-1">
                        <span className="font-mono text-slate-900 break-all">{row.email}</span>
                        {classificationBadge(row.classification)}
                        {verificationBadge(row.verification_status)}
                      </div>
                    ) : (
                      <div className="text-slate-400">No public email found</div>
                    )}
                  </div>

                  <div className="flex items-center justify-between gap-2 pt-2 border-t border-slate-100">
                    <span className="text-[11px] text-slate-500 uppercase font-semibold">
                      {row.company_status}
                    </span>
                    <button
                      type="button"
                      onClick={() => openEvidenceDrawer(row.company_id)}
                      className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg border border-slate-300 text-xs font-medium text-slate-700 hover:bg-slate-50"
                    >
                      <RiInformationLine size={14} /> Evidence ({row.evidence_count})
                    </button>
                  </div>
                </div>
              ))
            )}
          </div>

          {/* Desktop Results Table */}
          <div className="hidden md:block bg-white rounded-xl border border-slate-200 shadow-sm overflow-x-auto">
            <table className="min-w-[820px] w-full divide-y divide-slate-200 text-sm">
              <thead className="bg-slate-50 text-left text-xs font-semibold text-slate-600">
                <tr>
                  <th className="p-3 w-10">
                    <input
                      type="checkbox"
                      className="rounded"
                      checked={allVisibleSelected}
                      onChange={(e) => toggleSelectAll(e.target.checked)}
                    />
                  </th>
                  <th className="p-3">Company &amp; Website</th>
                  <th className="p-3">Country &amp; Timezone</th>
                  <th className="p-3">Decision-Maker</th>
                  <th className="p-3">Email &amp; Evidence Class</th>
                  <th className="p-3">Verification</th>
                  <th className="p-3">ICP Score</th>
                  <th className="p-3 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {leadsData.items.length === 0 ? (
                  <tr>
                    <td colSpan={8} className="p-8 text-center text-slate-500 text-sm">
                      No discovered leads match these filters yet. Start a discovery run from the ICP Builder tab.
                    </td>
                  </tr>
                ) : (
                  leadsData.items.map((row) => (
                    <tr key={row.row_key} className="hover:bg-slate-50/80">
                      <td className="p-3">
                        <input
                          type="checkbox"
                          checked={Boolean(selectedRows[row.row_key])}
                          onChange={(e) =>
                            setSelectedRows((prev) => ({
                              ...prev,
                              [row.row_key]: e.target.checked,
                            }))
                          }
                        />
                      </td>
                      <td className="p-3">
                        <div className="font-semibold text-slate-900">{row.company_name}</div>
                        <a
                          href={row.website_url}
                          target="_blank"
                          rel="noreferrer"
                          className="inline-flex items-center gap-1 text-xs text-sky-700 hover:underline"
                        >
                          <RiGlobalLine size={12} /> {row.domain}
                        </a>
                        {row.company_status === 'imported' && (
                          <span className="ml-2 text-[10px] font-semibold px-1.5 py-0.5 rounded bg-emerald-50 text-emerald-700">
                            Imported
                          </span>
                        )}
                      </td>
                      <td className="p-3 text-xs">
                        <div className="font-medium text-slate-800">
                          {[row.city, row.country].filter(Boolean).join(', ') || 'Unknown'}
                        </div>
                        <div className="text-slate-500">
                          {row.iana_timezone ? `${row.iana_timezone} (${row.timezone_confidence})` : 'Timezone unknown'}
                        </div>
                      </td>
                      <td className="p-3">
                        {row.full_name ? (
                          <div>
                            <div className="font-medium text-slate-900">{row.full_name}</div>
                            <div className="text-xs text-slate-500">
                              {row.title_raw || 'Leadership'}{' '}
                              {row.role_category && (
                                <span className="ml-1 px-1.5 py-0.5 rounded bg-slate-100 text-slate-700 text-[10px] font-semibold uppercase">
                                  {row.role_category}
                                </span>
                              )}
                            </div>
                          </div>
                        ) : (
                          <span className="text-xs text-slate-400">Company contact only</span>
                        )}
                      </td>
                      <td className="p-3">
                        {row.email ? (
                          <div className="space-y-1">
                            <div className="font-mono text-xs text-slate-900">{row.email}</div>
                            <div className="flex items-center gap-1">
                              {classificationBadge(row.classification)}
                              {row.is_role_based && (
                                <span className="px-1.5 py-0.5 rounded bg-slate-100 text-slate-600 text-[10px]">
                                  Role email
                                </span>
                              )}
                            </div>
                          </div>
                        ) : (
                          <span className="text-xs text-slate-400">No public email found</span>
                        )}
                      </td>
                      <td className="p-3">
                        {row.email ? verificationBadge(row.verification_status) : '—'}
                      </td>
                      <td className="p-3">{scoreBadge(row.total_score)}</td>
                      <td className="p-3 text-right">
                        <button
                          type="button"
                          onClick={() => openEvidenceDrawer(row.company_id)}
                          className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-slate-300 text-xs font-medium text-slate-700 hover:bg-slate-100"
                        >
                          <RiInformationLine size={14} /> Evidence ({row.evidence_count})
                        </button>
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* EVIDENCE & SCORE DRAWER */}
      {evidenceCompanyId !== null && (
        <div
          className="fixed inset-0 z-50 bg-slate-900/50 backdrop-blur-[1px] flex justify-end"
          onClick={() => {
            setEvidenceCompanyId(null);
            setEvidenceDetail(null);
          }}
        >
          <div
            className="w-full sm:max-w-xl bg-white h-full max-h-[100dvh] overflow-y-auto p-5 sm:p-6 shadow-xl space-y-5"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between border-b border-slate-200 pb-3">
              <div>
                <h2 className="text-lg font-bold text-slate-900">
                  {evidenceDetail?.company?.name || 'Provenance & Score Detail'}
                </h2>
                <p className="text-xs text-slate-500">{evidenceDetail?.company?.website_url}</p>
              </div>
              <button
                type="button"
                onClick={() => {
                  setEvidenceCompanyId(null);
                  setEvidenceDetail(null);
                }}
                className="p-1.5 rounded-lg hover:bg-slate-100"
              >
                <RiCloseLine size={20} />
              </button>
            </div>

            {!evidenceDetail ? (
              <p className="text-sm text-slate-500">Loading provenance details...</p>
            ) : (
              <>
                <div className="flex flex-wrap gap-2">
                  <button
                    type="button"
                    onClick={() => handleCompanyStatus(evidenceDetail.company.id, 'saved')}
                    className="px-3 py-1.5 rounded-lg bg-emerald-600 text-white text-xs font-semibold"
                  >
                    Mark Saved
                  </button>
                  <button
                    type="button"
                    onClick={() => handleCompanyStatus(evidenceDetail.company.id, 'excluded')}
                    className="px-3 py-1.5 rounded-lg border border-slate-300 text-slate-700 text-xs font-medium"
                  >
                    Exclude Company
                  </button>
                </div>

                {/* Score breakdown */}
                {evidenceDetail.scores?.length > 0 && (
                  <div className="p-4 rounded-xl bg-slate-50 border border-slate-200 space-y-2">
                    <div className="flex items-center justify-between">
                      <span className="text-sm font-semibold text-slate-900">Explainable ICP Score</span>
                      {scoreBadge(evidenceDetail.scores[0].total_score)}
                    </div>
                    <div className="grid grid-cols-3 gap-2 text-xs pt-1">
                      <div>Industry: {evidenceDetail.scores[0].industry_score}</div>
                      <div>Geography: {evidenceDetail.scores[0].geography_score}</div>
                      <div>Decision Maker: {evidenceDetail.scores[0].decision_maker_score}</div>
                      <div>Size: {evidenceDetail.scores[0].size_score}</div>
                      <div>Legitimacy: {evidenceDetail.scores[0].legitimacy_score}</div>
                      <div>Email Quality: {evidenceDetail.scores[0].email_score}</div>
                    </div>
                    <ul className="list-disc pl-4 text-xs text-slate-600 space-y-0.5 pt-1">
                      {(evidenceDetail.scores[0].score_reasons || []).map((r, i) => (
                        <li key={i}>{r}</li>
                      ))}
                    </ul>
                  </div>
                )}

                {/* Extracted People */}
                <div className="space-y-2">
                  <h3 className="text-sm font-semibold text-slate-900">Extracted Decision-Makers</h3>
                  {evidenceDetail.people.length === 0 ? (
                    <p className="text-xs text-slate-500">No named people extracted.</p>
                  ) : (
                    evidenceDetail.people.map((p) => (
                      <div key={p.id} className="p-3 rounded-lg border border-slate-200 text-xs space-y-1">
                        {editPerson.id === p.id ? (
                          <div className="space-y-2">
                            <input
                              type="text"
                              value={editPerson.full_name}
                              onChange={(e) => setEditPerson({ ...editPerson, full_name: e.target.value })}
                              className="w-full px-2 py-1 rounded border border-slate-300"
                            />
                            <input
                              type="text"
                              value={editPerson.title_raw}
                              onChange={(e) => setEditPerson({ ...editPerson, title_raw: e.target.value })}
                              className="w-full px-2 py-1 rounded border border-slate-300"
                            />
                            <div className="flex gap-2">
                              <button
                                type="button"
                                onClick={handleSavePersonEdit}
                                className="px-2.5 py-1 rounded bg-emerald-600 text-white font-semibold"
                              >
                                Save
                              </button>
                              <button
                                type="button"
                                onClick={() => setEditPerson({ id: null, full_name: '', title_raw: '' })}
                                className="px-2.5 py-1 rounded border border-slate-300"
                              >
                                Cancel
                              </button>
                            </div>
                          </div>
                        ) : (
                          <div className="flex items-start justify-between">
                            <div>
                              <div className="font-semibold text-slate-900">{p.full_name}</div>
                              <div className="text-slate-600">
                                {p.title_raw || 'Leadership'} · Category: <span className="font-semibold">{p.role_category}</span>
                              </div>
                            </div>
                            <button
                              type="button"
                              onClick={() =>
                                setEditPerson({
                                  id: p.id,
                                  full_name: p.full_name,
                                  title_raw: p.title_raw || '',
                                })
                              }
                              className="text-sky-700 hover:underline"
                            >
                              Edit
                            </button>
                          </div>
                        )}
                      </div>
                    ))
                  )}
                </div>

                {/* Email Diagnostics */}
                <div className="space-y-2">
                  <h3 className="text-sm font-semibold text-slate-900">Email Diagnostics</h3>
                  {evidenceDetail.emails.map((em) => (
                    <div key={em.id} className="p-3 rounded-lg border border-slate-200 text-xs space-y-1">
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-mono font-semibold text-slate-900">{em.email}</span>
                        <div className="flex gap-1">
                          {classificationBadge(em.classification)}
                          {verificationBadge(em.verification_status)}
                        </div>
                      </div>
                      <div className="text-slate-600">{em.verification_note}</div>
                    </div>
                  ))}
                </div>

                {/* Source Provenance */}
                <div className="space-y-2">
                  <h3 className="text-sm font-semibold text-slate-900">Source Provenance Audit Trail</h3>
                  {evidenceDetail.evidences.map((ev) => (
                    <div key={ev.id} className="p-3 rounded-lg border border-slate-200 bg-slate-50 text-xs space-y-1">
                      <div className="flex items-center justify-between">
                        <span className="font-semibold text-slate-800 uppercase">{ev.field_name}</span>
                        <span className="text-slate-500">{ev.source_provider} {ev.source_license ? `(${ev.source_license})` : ''}</span>
                      </div>
                      {ev.source_url && (
                        <a href={ev.source_url} target="_blank" rel="noreferrer" className="text-sky-700 hover:underline break-all block">
                          {ev.source_url}
                        </a>
                      )}
                      {ev.snippet && <p className="text-slate-600 italic">"{ev.snippet}"</p>}
                    </div>
                  ))}
                </div>
              </>
            )}
          </div>
        </div>
      )}

      {/* IMPORT TO CAMPAIGN MODAL */}
      {importModalOpen && (
        <div
          className="fixed inset-0 z-50 bg-slate-900/50 backdrop-blur-[1px] flex items-center justify-center p-4"
          onClick={() => setImportModalOpen(false)}
        >
          <div
            className="w-full max-w-md max-h-[90dvh] overflow-y-auto bg-white rounded-2xl p-5 sm:p-6 shadow-xl space-y-4"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between">
              <h2 className="text-lg font-bold text-slate-900">Import to Existing Campaign</h2>
              <button type="button" onClick={() => setImportModalOpen(false)} className="p-1 hover:bg-slate-100 rounded">
                <RiCloseLine size={18} />
              </button>
            </div>

            {importResult ? (
              <div className="space-y-3 text-sm">
                <div className="p-4 rounded-xl bg-emerald-50 border border-emerald-200 text-emerald-900 space-y-1">
                  <div className="font-semibold flex items-center gap-1.5">
                    <RiCheckDoubleLine size={17} /> Import Complete
                  </div>
                  <div>Imported: {importResult.imported}</div>
                  <div>Already enrolled: {importResult.already_enrolled}</div>
                  <div>Skipped inferred: {importResult.skipped_inferred}</div>
                  <div>Skipped invalid/suppressed: {importResult.skipped_invalid + importResult.skipped_suppressed}</div>
                </div>
                <div className="flex justify-end gap-2">
                  <Link
                    to={`/campaigns/${importResult.campaign_id || importOptions.campaign_id}`}
                    className="px-4 py-2 rounded-lg bg-emerald-600 text-white font-semibold"
                  >
                    Open Campaign →
                  </Link>
                  <button
                    type="button"
                    onClick={() => setImportModalOpen(false)}
                    className="px-4 py-2 rounded-lg border border-slate-300"
                  >
                    Close
                  </button>
                </div>
              </div>
            ) : (
              <>
                <div>
                  <label className="block text-xs font-semibold text-slate-700 mb-1">Target sellGym Campaign *</label>
                  <select
                    value={importOptions.campaign_id}
                    onChange={(e) => setImportOptions({ ...importOptions, campaign_id: e.target.value })}
                    className="w-full px-3 py-2 rounded-lg border border-slate-300 text-sm"
                  >
                    <option value="">Select campaign...</option>
                    {campaigns.map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.name} ({c.status})
                      </option>
                    ))}
                  </select>
                </div>

                <div className="p-3 rounded-lg bg-slate-50 border border-slate-200 text-xs text-slate-600 space-y-1">
                  <div className="font-semibold text-slate-800">Merge-tag Mapping Preview</div>
                  <div>{"{{name}}"} → Decision-Maker Full Name</div>
                  <div>{"{{company}} / {{companyname}}"} → Discovered Company Name</div>
                  <div>{"{{title}}"} → Job Title</div>
                </div>

                <div className="space-y-2 text-xs text-slate-700">
                  <label className="flex items-center gap-2">
                    <input
                      type="checkbox"
                      checked={importOptions.skip_duplicates}
                      onChange={(e) => setImportOptions({ ...importOptions, skip_duplicates: e.target.checked })}
                    />
                    Skip leads already enrolled in another campaign
                  </label>
                  <label className="flex items-center gap-2">
                    <input
                      type="checkbox"
                      checked={importOptions.include_role_based}
                      onChange={(e) => setImportOptions({ ...importOptions, include_role_based: e.target.checked })}
                    />
                    Include role-based addresses (info@, contact@)
                  </label>
                  <label className="flex items-center gap-2">
                    <input
                      type="checkbox"
                      checked={importOptions.include_inferred}
                      onChange={(e) => setImportOptions({ ...importOptions, include_inferred: e.target.checked })}
                    />
                    <span className="flex items-center gap-1">
                      Include pattern-inferred emails <RiAlertLine className="text-amber-600" />
                    </span>
                  </label>
                </div>

                <div className="flex justify-end gap-2 pt-2">
                  <button
                    type="button"
                    onClick={() => setImportModalOpen(false)}
                    className="px-4 py-2 rounded-lg border border-slate-300 text-sm"
                  >
                    Cancel
                  </button>
                  <button
                    type="button"
                    onClick={handleImportToCampaign}
                    className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white text-sm font-semibold"
                  >
                    <RiShieldCheckLine size={16} /> Import Selected ({selectedList.length})
                  </button>
                </div>
              </>
            )}
          </div>
        </div>
      )}
      </div>
    </div>
  );
}
