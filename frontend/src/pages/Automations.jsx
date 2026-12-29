import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  RiCalendarEventLine,
  RiAddLine,
  RiDeleteBinLine,
  RiPlayLine,
  RiEyeLine,
  RiHistoryLine,
  RiCloseLine,
  RiCheckLine,
  RiAlertLine,
  RiShieldCheckLine,
  RiPauseCircleLine,
  RiCheckboxCircleLine,
} from 'react-icons/ri';
import { api } from '../api';

const TRIGGER_LABELS = {
  renewal_date: 'Renewal Date',
  birthday: 'Birthday',
  anniversary: 'Anniversary',
  next_followup_date: 'Next Follow-Up Date',
  festival: 'Festival Date',
};

const STAGE_OPTIONS = [
  { value: '', label: 'Any client stage' },
  { value: 'active', label: 'Active' },
  { value: 'renewal_due', label: 'Renewal Due' },
  { value: 'follow_up', label: 'Follow Up' },
  { value: 'at_risk', label: 'At Risk' },
  { value: 'past_client', label: 'Past Client' },
  { value: 'prospect', label: 'Prospect' },
];

const EMPTY_FORM = {
  name: '',
  trigger_type: 'renewal_date',
  days_offset: -30,
  festival_key: '',
  festival_date: '2027-10-29',
  repeat_annually: true,
  campaign_id: '',
  tag_filter: '',
  stage_filter: '',
  country_filter: '',
  enabled: false,
};

function describeOffset(days) {
  const n = Number(days) || 0;
  if (n === 0) return 'On the day';
  if (n < 0) return `${Math.abs(n)} day${Math.abs(n) === 1 ? '' : 's'} before`;
  return `${n} day${n === 1 ? '' : 's'} after`;
}

function actionBadgeClass(action) {
  if (action === 'enrolled' || action === 'would_enroll') {
    return 'bg-emerald-100 text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-300';
  }
  if (action === 'skipped_unapproved') {
    return 'bg-amber-100 text-amber-800 dark:bg-amber-900/40 dark:text-amber-300';
  }
  if (action === 'skipped_suppressed' || action === 'skipped_opted_out') {
    return 'bg-rose-100 text-rose-800 dark:bg-rose-900/40 dark:text-rose-300';
  }
  return 'bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-300';
}

export default function Automations() {
  const [data, setData] = useState({ items: [], summary: {}, presets: [], festival_calendar: [] });
  const [campaigns, setCampaigns] = useState([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  const [showModal, setShowModal] = useState(false);
  const [editingId, setEditingId] = useState(null);
  const [form, setForm] = useState(EMPTY_FORM);

  const [drawer, setDrawer] = useState(null); // { type: 'preview'|'runs', rule, payload }

  const loadAll = useCallback(async () => {
    try {
      const [autoRes, campRes] = await Promise.all([
        api.get('/crm/automations'),
        api.get('/campaigns').catch(() => []),
      ]);
      setData({
        items: autoRes?.items || [],
        summary: autoRes?.summary || {},
        presets: autoRes?.presets || [],
        festival_calendar: autoRes?.festival_calendar || [],
        country_options: autoRes?.country_options || [],
      });
      setCampaigns(Array.isArray(campRes) ? campRes : campRes?.items || []);
      setError('');
    } catch (err) {
      setError(err?.message || 'Could not load date automations');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadAll();
  }, [loadAll]);

  const openCreate = (preset = null) => {
    setEditingId(null);
    setError('');
    const defaultCampaignId = campaigns[0]?.id ? String(campaigns[0].id) : '';
    if (preset) {
      setForm({
        ...EMPTY_FORM,
        name: preset.name,
        trigger_type: preset.trigger_type,
        days_offset: preset.days_offset ?? 0,
        festival_key: preset.festival_key || '',
        festival_date: preset.festival_date || '2027-10-29',
        repeat_annually: preset.repeat_annually ?? true,
        campaign_id: defaultCampaignId,
        country_filter: preset.country_filter || '',
        enabled: false,
      });
    } else {
      setForm({ ...EMPTY_FORM, campaign_id: defaultCampaignId });
    }
    setShowModal(true);
  };

  const openEdit = (rule) => {
    setEditingId(rule.id);
    setError('');
    setForm({
      name: rule.name || '',
      trigger_type: rule.trigger_type || 'renewal_date',
      days_offset: rule.days_offset ?? 0,
      festival_key: rule.festival_key || '',
      festival_date: rule.festival_date || '2027-10-29',
      repeat_annually: Boolean(rule.repeat_annually),
      campaign_id: String(rule.campaign_id || ''),
      tag_filter: rule.tag_filter || '',
      stage_filter: rule.stage_filter || '',
      country_filter: rule.country_filter || '',
      enabled: Boolean(rule.enabled),
    });
    setShowModal(true);
  };

  const handleSave = async (e) => {
    e.preventDefault();
    if (!form.campaign_id) {
      setError('Select a target campaign first.');
      return;
    }
    setBusy(true);
    setError('');
    const payload = {
      name: form.name.trim(),
      trigger_type: form.trigger_type,
      days_offset: Number(form.days_offset) || 0,
      festival_date: form.trigger_type === 'festival' ? form.festival_date : null,
      festival_key: form.trigger_type === 'festival' ? form.festival_key || null : null,
      repeat_annually: Boolean(form.repeat_annually),
      campaign_id: Number(form.campaign_id),
      tag_filter: form.tag_filter.trim() || null,
      stage_filter: form.stage_filter || null,
      country_filter: form.country_filter.trim().toUpperCase() || null,
      enabled: Boolean(form.enabled),
    };
    try {
      if (editingId) {
        await api.put(`/crm/automations/${editingId}`, payload);
        setNotice('Automation rule updated.');
      } else {
        await api.post('/crm/automations', payload);
        setNotice('Automation created (paused by default until you enable it).');
      }
      setShowModal(false);
      await loadAll();
    } catch (err) {
      setError(err?.message || 'Could not save automation rule');
    } finally {
      setBusy(false);
    }
  };

  const handleToggle = async (rule) => {
    setBusy(true);
    try {
      await api.put(`/crm/automations/${rule.id}`, { enabled: !rule.enabled });
      setNotice(`"${rule.name}" ${!rule.enabled ? 'enabled' : 'paused'}.`);
      await loadAll();
    } catch (err) {
      setError(err?.message || 'Could not toggle automation');
    } finally {
      setBusy(false);
    }
  };

  const handleDelete = async (rule) => {
    if (!window.confirm(`Delete automation "${rule.name}"? Campaign history will remain intact.`)) return;
    setBusy(true);
    try {
      await api.delete(`/crm/automations/${rule.id}`);
      if (drawer?.rule?.id === rule.id) setDrawer(null);
      setNotice(`Deleted "${rule.name}".`);
      await loadAll();
    } catch (err) {
      setError(err?.message || 'Could not delete automation');
    } finally {
      setBusy(false);
    }
  };

  const handlePreview = async (rule) => {
    setBusy(true);
    setError('');
    try {
      const res = await api.post(`/crm/automations/${rule.id}/preview`, {});
      setDrawer({ type: 'preview', rule, payload: res });
    } catch (err) {
      setError(err?.message || 'Preview failed');
    } finally {
      setBusy(false);
    }
  };

  const handleRunNow = async (rule) => {
    setBusy(true);
    setError('');
    try {
      const res = await api.post(`/crm/automations/${rule.id}/run-now`, {});
      setDrawer({ type: 'preview', rule, payload: res });
      setNotice(
        `Ran "${rule.name}": ${res.enrolled} enrolled, ${res.skipped} skipped` +
          (!res.campaign_authorized ? ' (target campaign requires approval before enrolling).' : '.')
      );
      await loadAll();
    } catch (err) {
      setError(err?.message || 'Manual run failed');
    } finally {
      setBusy(false);
    }
  };

  const handleViewRuns = async (rule) => {
    setBusy(true);
    setError('');
    try {
      const res = await api.get(`/crm/automations/${rule.id}/runs`);
      setDrawer({ type: 'runs', rule, payload: res });
    } catch (err) {
      setError(err?.message || 'Could not load run history');
    } finally {
      setBusy(false);
    }
  };

  const selectedCampaign = campaigns.find((c) => String(c.id) === String(form.campaign_id));

  return (
    <div className="min-h-0 flex-1 overflow-y-auto overflow-x-hidden w-full bg-slate-50 dark:bg-slate-950">
      <div className="max-w-7xl mx-auto p-4 sm:p-6 lg:p-8 pb-24 sm:pb-12 space-y-6">
        {/* Header */}
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
          <div>
            <div className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-semibold bg-emerald-100 text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-300 mb-2">
              <RiShieldCheckLine size={14} />
              Uses Existing Approval Gate, Timezone &amp; Stop-on-Reply
            </div>
            <h1 className="text-2xl sm:text-3xl font-bold text-slate-900 dark:text-white tracking-tight">
              Date Automations &amp; Recurrence
            </h1>
            <p className="text-sm text-slate-600 dark:text-slate-400 mt-1">
              Automatically enroll eligible clients on renewals, birthdays, anniversaries, follow-up dates, and festivals into approved campaigns using each prospect&apos;s local date.
            </p>
          </div>
          <button
            type="button"
            onClick={() => openCreate(null)}
            className="inline-flex items-center gap-1.5 px-4 py-2.5 rounded-xl bg-emerald-600 text-white text-sm font-semibold hover:bg-emerald-700 shadow-sm shrink-0"
          >
            <RiAddLine size={18} />
            New Automation
          </button>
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

        {/* KPI Cards */}
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 sm:gap-4">
          {[
            { label: 'Total Rules', value: data.summary.total ?? 0, tone: 'text-slate-900 dark:text-white' },
            { label: 'Active Rules', value: data.summary.enabled ?? 0, tone: 'text-emerald-600 dark:text-emerald-400' },
            { label: 'Waiting Approval', value: data.summary.waiting_approval ?? 0, tone: 'text-amber-600 dark:text-amber-400' },
            { label: 'Last Run Enrolled', value: data.summary.last_enrolled_total ?? 0, tone: 'text-indigo-600 dark:text-indigo-400' },
          ].map((k) => (
            <div key={k.label} className="rounded-2xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 p-4">
              <div className="text-xs font-medium text-slate-500 dark:text-slate-400">{k.label}</div>
              <div className={`text-2xl font-bold mt-1 ${k.tone}`}>{k.value}</div>
            </div>
          ))}
        </div>

        {/* Quick-Start Presets */}
        {data.presets.length > 0 && (
          <div className="rounded-2xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 p-4 sm:p-5 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-sm font-bold text-slate-900 dark:text-white">Quick-Start Presets</h2>
              <Link to="/templates" className="text-xs font-semibold text-emerald-600 hover:underline">
                Build matching email templates →
              </Link>
            </div>
            <div className="flex flex-wrap gap-2">
              {data.presets.map((p) => (
                <button
                  key={p.key}
                  type="button"
                  onClick={() => openCreate(p)}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full text-xs font-medium border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 text-slate-700 dark:text-slate-200 hover:border-emerald-500 hover:text-emerald-700 dark:hover:text-emerald-300 transition"
                >
                  <RiAddLine size={13} />
                  {p.name}
                </button>
              ))}
            </div>
          </div>
        )}

        {/* Rules List */}
        <div className="space-y-3">
          <h2 className="text-xs font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400">
            Configured Automations ({data.items.length})
          </h2>

          {loading ? (
            <div className="text-sm text-slate-500 py-6">Loading automations…</div>
          ) : data.items.length === 0 ? (
            <div className="rounded-2xl border border-dashed border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 p-8 text-center">
              <RiCalendarEventLine className="mx-auto text-slate-400 mb-2" size={28} />
              <div className="text-sm font-semibold text-slate-800 dark:text-slate-200">
                No date automations yet
              </div>
              <p className="text-xs text-slate-500 dark:text-slate-400 mt-1 max-w-md mx-auto">
                Click any quick-start preset above to schedule renewal reminders, birthday greetings, or annual festival wishes linked to an approved campaign.
              </p>
            </div>
          ) : (
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
              {data.items.map((rule) => (
                <div
                  key={rule.id}
                  className="rounded-2xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 p-4 sm:p-5 flex flex-col gap-3"
                >
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-1.5 mb-1">
                        <span
                          className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-semibold ${
                            rule.enabled
                              ? 'bg-emerald-100 text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-300'
                              : 'bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-400'
                          }`}
                        >
                          {rule.enabled ? <RiCheckboxCircleLine size={12} /> : <RiPauseCircleLine size={12} />}
                          {rule.enabled ? 'Active' : 'Paused'}
                        </span>
                        <span className="px-2 py-0.5 rounded-full text-[11px] font-semibold bg-indigo-50 text-indigo-700 dark:bg-indigo-900/40 dark:text-indigo-300">
                          {TRIGGER_LABELS[rule.trigger_type] || rule.trigger_type}
                        </span>
                        {rule.repeat_annually && (
                          <span className="px-2 py-0.5 rounded-full text-[11px] font-medium bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300">
                            Annual
                          </span>
                        )}
                      </div>
                      <h3 className="text-base font-bold text-slate-900 dark:text-white truncate">{rule.name}</h3>
                      <p className="text-xs text-slate-500 dark:text-slate-400 mt-0.5">
                        Timing: <strong className="text-slate-700 dark:text-slate-200">{describeOffset(rule.days_offset)}</strong>
                        {rule.trigger_type === 'festival' && rule.festival_date ? ` (${rule.festival_date})` : ''}
                        {rule.country_filter ? ` · Country: ${rule.country_filter}` : ''}
                        {rule.stage_filter ? ` · Stage: ${rule.stage_filter}` : ''}
                        {rule.tag_filter ? ` · Tag: ${rule.tag_filter}` : ''}
                      </p>
                    </div>
                  </div>

                  {/* Linked campaign status */}
                  <div
                    className={`rounded-xl px-3 py-2 text-xs flex items-center justify-between gap-2 ${
                      rule.campaign_authorized
                        ? 'bg-emerald-50 text-emerald-800 dark:bg-emerald-950/40 dark:text-emerald-300'
                        : 'bg-amber-50 text-amber-800 dark:bg-amber-950/40 dark:text-amber-200'
                    }`}
                  >
                    <div className="truncate">
                      Campaign:{' '}
                      <Link to={`/campaigns/${rule.campaign_id}`} className="font-semibold underline">
                        {rule.campaign_name || `#${rule.campaign_id}`}
                      </Link>
                      {' · '}
                      {rule.campaign_authorized ? 'Approved & ready' : rule.campaign_auth_reason || 'Needs approval'}
                    </div>
                    <span className="shrink-0 font-semibold uppercase text-[10px]">
                      {rule.campaign_approval_status}
                    </span>
                  </div>

                  <div className="text-[11px] text-slate-500 dark:text-slate-400 flex items-center justify-between">
                    <span>
                      Last run: {rule.last_run_at ? new Date(rule.last_run_at).toLocaleString() : 'Never'}
                    </span>
                    <span>Last enrolled: {rule.last_enrolled_count}</span>
                  </div>

                  {/* Actions */}
                  <div className="flex flex-wrap items-center gap-2 pt-2 border-t border-slate-100 dark:border-slate-800">
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => handleToggle(rule)}
                      className="px-3 py-1.5 rounded-lg text-xs font-semibold border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 text-slate-700 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800"
                    >
                      {rule.enabled ? 'Pause' : 'Enable'}
                    </button>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => handlePreview(rule)}
                      className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg text-xs font-medium text-slate-700 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800"
                    >
                      <RiEyeLine size={14} /> Preview
                    </button>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => handleRunNow(rule)}
                      className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg text-xs font-semibold text-emerald-700 dark:text-emerald-300 hover:bg-emerald-50 dark:hover:bg-emerald-950/50"
                    >
                      <RiPlayLine size={14} /> Run Now
                    </button>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => handleViewRuns(rule)}
                      className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg text-xs font-medium text-slate-600 dark:text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-800"
                    >
                      <RiHistoryLine size={14} /> History
                    </button>
                    <button
                      type="button"
                      onClick={() => openEdit(rule)}
                      className="ml-auto px-2.5 py-1.5 rounded-lg text-xs font-medium text-indigo-600 dark:text-indigo-400 hover:bg-indigo-50 dark:hover:bg-indigo-950/40"
                    >
                      Edit
                    </button>
                    <button
                      type="button"
                      onClick={() => handleDelete(rule)}
                      className="p-1.5 rounded-lg text-rose-600 hover:bg-rose-50 dark:hover:bg-rose-950/40"
                      aria-label={`Delete ${rule.name}`}
                    >
                      <RiDeleteBinLine size={15} />
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* Preview / Run History Panel */}
        {drawer && (
          <div className="rounded-2xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 overflow-hidden shadow-sm">
            <div className="p-4 border-b border-slate-100 dark:border-slate-800 flex items-center justify-between gap-2 bg-slate-50 dark:bg-slate-900/70">
              <div>
                <h3 className="text-sm font-bold text-slate-900 dark:text-white">
                  {drawer.type === 'runs' ? 'Run Audit History' : drawer.payload?.dry_run ? 'Dry-Run Match Preview' : 'Manual Run Result'} — {drawer.rule.name}
                </h3>
                {drawer.type === 'preview' && (
                  <p className="text-xs text-slate-500 mt-0.5">
                    Matched: {drawer.payload?.matched ?? 0} · Enrolled: {drawer.payload?.enrolled ?? 0} · Skipped: {drawer.payload?.skipped ?? 0}
                  </p>
                )}
              </div>
              <button type="button" onClick={() => setDrawer(null)} className="text-slate-400 hover:text-slate-600">
                <RiCloseLine size={20} />
              </button>
            </div>
            <div className="overflow-x-auto">
              {(drawer.payload?.items || []).length === 0 ? (
                <div className="p-6 text-center text-xs text-slate-500">
                  {drawer.type === 'runs'
                    ? 'No run records logged yet.'
                    : 'No clients match this rule on their local date today.'}
                </div>
              ) : (
                <table className="w-full text-left text-xs">
                  <thead className="bg-slate-50 dark:bg-slate-950/60 text-slate-500 uppercase text-[10px] tracking-wider">
                    <tr>
                      <th className="px-4 py-2.5">Client</th>
                      <th className="px-4 py-2.5">Occurrence</th>
                      <th className="px-4 py-2.5">Outcome</th>
                      <th className="px-4 py-2.5">Reason</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                    {drawer.payload.items.map((it, idx) => {
                      const act = it.status || it.action;
                      return (
                        <tr key={`${it.lead_id}-${it.occurrence_key}-${idx}`}>
                          <td className="px-4 py-2.5 font-medium text-slate-800 dark:text-slate-200">
                            {it.name || it.email}
                            <div className="text-[11px] font-normal text-slate-400">{it.email}</div>
                          </td>
                          <td className="px-4 py-2.5 font-mono text-slate-600 dark:text-slate-300">
                            {it.occurrence_key}
                          </td>
                          <td className="px-4 py-2.5">
                            <span className={`px-2 py-0.5 rounded-full text-[11px] font-semibold ${actionBadgeClass(act)}`}>
                              {act}
                            </span>
                          </td>
                          <td className="px-4 py-2.5 text-slate-600 dark:text-slate-400">{it.reason}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              )}
            </div>
          </div>
        )}
      </div>

      {/* Create / Edit Modal */}
      {showModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-950/60 backdrop-blur-sm overflow-y-auto">
          <form
            onSubmit={handleSave}
            className="w-full max-w-lg rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 p-5 space-y-4 shadow-2xl my-auto"
          >
            <div className="flex items-center justify-between">
              <h3 className="text-base font-bold text-slate-900 dark:text-white">
                {editingId ? 'Edit Date Automation' : 'New Date Automation'}
              </h3>
              <button type="button" onClick={() => setShowModal(false)} className="text-slate-400 hover:text-slate-600">
                <RiCloseLine size={20} />
              </button>
            </div>

            <label className="block">
              <span className="text-xs font-medium text-slate-700 dark:text-slate-300">Rule Name</span>
              <input
                type="text"
                required
                value={form.name}
                onChange={(e) => setForm((p) => ({ ...p, name: e.target.value }))}
                placeholder="e.g. Renewal Reminder (30d before)"
                className="mt-1 w-full px-3 py-2 rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 text-sm text-slate-900 dark:text-white"
              />
            </label>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <label className="block">
                <span className="text-xs font-medium text-slate-700 dark:text-slate-300">Trigger Type</span>
                <select
                  value={form.trigger_type}
                  onChange={(e) => setForm((p) => ({ ...p, trigger_type: e.target.value }))}
                  className="mt-1 w-full px-3 py-2 rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 text-sm text-slate-900 dark:text-white"
                >
                  {Object.entries(TRIGGER_LABELS).map(([k, label]) => (
                    <option key={k} value={k}>{label}</option>
                  ))}
                </select>
              </label>

              <label className="block">
                <span className="text-xs font-medium text-slate-700 dark:text-slate-300">
                  Days Offset (-30 = 30d before)
                </span>
                <input
                  type="number"
                  min={-365}
                  max={365}
                  value={form.days_offset}
                  onChange={(e) => setForm((p) => ({ ...p, days_offset: e.target.value }))}
                  className="mt-1 w-full px-3 py-2 rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 text-sm text-slate-900 dark:text-white"
                />
              </label>
            </div>

            {form.trigger_type === 'festival' && (
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <label className="block">
                  <span className="text-xs font-medium text-slate-700 dark:text-slate-300">Festival Reference</span>
                  <select
                    value={form.festival_key}
                    onChange={(e) => {
                      const f = data.festival_calendar.find((x) => x.key === e.target.value);
                      setForm((p) => ({
                        ...p,
                        festival_key: e.target.value,
                        festival_date: f?.default_date || p.festival_date,
                        repeat_annually: f ? Boolean(f.fixed) : p.repeat_annually,
                      }));
                    }}
                    className="mt-1 w-full px-3 py-2 rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 text-sm text-slate-900 dark:text-white"
                  >
                    <option value="">Custom festival date</option>
                    {data.festival_calendar.map((f) => (
                      <option key={f.key} value={f.key}>{f.label}</option>
                    ))}
                  </select>
                </label>
                <label className="block">
                  <span className="text-xs font-medium text-slate-700 dark:text-slate-300">Festival Date</span>
                  <input
                    type="date"
                    required
                    value={form.festival_date}
                    onChange={(e) => setForm((p) => ({ ...p, festival_date: e.target.value }))}
                    className="mt-1 w-full px-3 py-2 rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 text-sm text-slate-900 dark:text-white"
                  />
                </label>
              </div>
            )}

            <label className="block">
              <span className="text-xs font-medium text-slate-700 dark:text-slate-300">Target Campaign</span>
              <select
                required
                value={form.campaign_id}
                onChange={(e) => setForm((p) => ({ ...p, campaign_id: e.target.value }))}
                className="mt-1 w-full px-3 py-2 rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 text-sm text-slate-900 dark:text-white"
              >
                <option value="">Select campaign…</option>
                {campaigns.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name} ({c.approval_status || c.status || 'draft'})
                  </option>
                ))}
              </select>
              {selectedCampaign && selectedCampaign.approval_status !== 'APPROVED' && (
                <p className="text-[11px] text-amber-600 dark:text-amber-400 mt-1">
                  Note: This campaign is not yet approved. Automation rules will safely skip enrolling until you click Start/Approve on the campaign.
                </p>
              )}
            </label>

            <label className="block">
              <span className="text-xs font-medium text-slate-700 dark:text-slate-300">
                Country Filter (optional, e.g. IN or US,GB,AU,DE)
              </span>
              <input
                type="text"
                placeholder="Blank = all countries · e.g. IN, US, GB, AE"
                value={form.country_filter}
                onChange={(e) => setForm((p) => ({ ...p, country_filter: e.target.value.toUpperCase() }))}
                className="mt-1 w-full px-3 py-2 rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 text-sm text-slate-900 dark:text-white"
              />
              <div className="flex flex-wrap gap-1.5 mt-1.5">
                {['IN', 'US', 'GB', 'AU', 'CA', 'AE', 'DE'].map((code) => {
                  const selected = (form.country_filter || '').split(',').map((s) => s.trim()).filter(Boolean).includes(code);
                  return (
                    <button
                      key={code}
                      type="button"
                      onClick={() => {
                        const cur = (form.country_filter || '').split(',').map((s) => s.trim()).filter(Boolean);
                        const next = cur.includes(code) ? cur.filter((c) => c !== code) : [...cur, code];
                        setForm((p) => ({ ...p, country_filter: next.join(',') }));
                      }}
                      className={`px-2 py-0.5 rounded-full text-[10px] font-bold border ${
                        selected
                          ? 'bg-[#062056] text-white border-[#062056]'
                          : 'bg-white text-slate-600 border-slate-200 hover:border-slate-400'
                      }`}
                    >
                      {code}
                    </button>
                  );
                })}
              </div>
            </label>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <label className="block">
                <span className="text-xs font-medium text-slate-700 dark:text-slate-300">Filter by Stage (optional)</span>
                <select
                  value={form.stage_filter}
                  onChange={(e) => setForm((p) => ({ ...p, stage_filter: e.target.value }))}
                  className="mt-1 w-full px-3 py-2 rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 text-sm text-slate-900 dark:text-white"
                >
                  {STAGE_OPTIONS.map((s) => (
                    <option key={s.value} value={s.value}>{s.label}</option>
                  ))}
                </select>
              </label>
              <label className="block">
                <span className="text-xs font-medium text-slate-700 dark:text-slate-300">Filter by Tag (optional)</span>
                <input
                  type="text"
                  placeholder="e.g. retainer"
                  value={form.tag_filter}
                  onChange={(e) => setForm((p) => ({ ...p, tag_filter: e.target.value }))}
                  className="mt-1 w-full px-3 py-2 rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 text-sm text-slate-900 dark:text-white"
                />
              </label>
            </div>

            <div className="flex flex-wrap items-center gap-5 pt-1">
              <label className="inline-flex items-center gap-2 text-xs text-slate-700 dark:text-slate-300 cursor-pointer">
                <input
                  type="checkbox"
                  checked={form.repeat_annually}
                  onChange={(e) => setForm((p) => ({ ...p, repeat_annually: e.target.checked }))}
                  className="rounded border-slate-300"
                />
                Repeat annually (once per client per year)
              </label>
              <label className="inline-flex items-center gap-2 text-xs text-slate-700 dark:text-slate-300 cursor-pointer">
                <input
                  type="checkbox"
                  checked={form.enabled}
                  onChange={(e) => setForm((p) => ({ ...p, enabled: e.target.checked }))}
                  className="rounded border-slate-300"
                />
                Enable hourly evaluation
              </label>
            </div>

            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setShowModal(false)}
                className="px-3.5 py-2 rounded-lg border border-slate-200 dark:border-slate-700 text-sm text-slate-700 dark:text-slate-300"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={busy || !form.campaign_id}
                className="px-4 py-2 rounded-lg bg-emerald-600 text-white text-sm font-semibold hover:bg-emerald-700 disabled:opacity-50"
              >
                {busy ? 'Saving…' : editingId ? 'Save Changes' : 'Create Automation'}
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}
