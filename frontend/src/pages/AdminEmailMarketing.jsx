import { useCallback, useEffect, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import {
  RiMailCheckLine,
  RiSendPlane2Line,
  RiEyeLine,
  RiEditLine,
  RiRefreshLine,
  RiShieldLine,
  RiAddLine,
} from 'react-icons/ri';
import { api } from '../api';
import { useNotify } from '../context/NotificationContext';
import { useAuth } from '../context/AuthContext';

const SEGMENTS = [
  { id: 'eligible_all', label: 'All Eligible (Opted-In) Customers' },
  { id: 'trial', label: 'Trial Customers' },
  { id: 'paid', label: 'Paid Customers' },
  { id: 'expired', label: 'Expired Subscriptions' },
  { id: 'recent', label: 'Recently Registered (7d)' },
  { id: 'inactive', label: 'Inactive Customers (14d+)' },
];

export default function AdminEmailMarketing() {
  const { user } = useAuth();
  const notify = useNotify();
  const location = useLocation();
  const navigate = useNavigate();
  const [tab, setTab] = useState('campaigns');
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);

  // Campaign composer state
  const [campForm, setCampForm] = useState({
    name: '',
    category: 'marketing',
    segment: 'eligible_all',
    subject: '',
    preheader: '',
    html_body: '<p>Hi {{first_name}},</p><p>Here is what is new inside sellGym this week.</p>',
    scheduled_at: '',
  });
  const [testEmail, setTestEmail] = useState('');
  const [previewHtml, setPreviewHtml] = useState('');
  const [previewSubject, setPreviewSubject] = useState('');
  const [editingTpl, setEditingTpl] = useState(null);
  const [suppressEmail, setSuppressEmail] = useState('');

  const loadOverview = useCallback(async () => {
    setLoading(true);
    try {
      const res = await api.get('/admin/email-marketing/overview');
      setData(res);
    } catch (e) {
      notify({ type: 'error', message: e.message || 'Failed to load email marketing overview' });
    } finally {
      setLoading(false);
    }
  }, [notify]);

  useEffect(() => {
    loadOverview();
  }, [loadOverview]);

  useEffect(() => {
    const incoming = location.state?.loadMarketingTemplate;
    if (incoming && incoming.subject && incoming.html_body) {
      setTab('campaigns');
      setCampForm((prev) => ({
        ...prev,
        name: incoming.name || prev.name,
        category: 'marketing',
        subject: incoming.subject,
        preheader: incoming.preheader || '',
        html_body: incoming.html_body,
        scheduled_at: '',
      }));
      notify({
        type: 'success',
        message: `Loaded "${incoming.name || 'Marketing Template'}" into unsent campaign draft.`,
      });
      navigate(location.pathname, { replace: true, state: null });
    }
  }, [location.pathname, location.state, navigate, notify]);

  if (user && !user.is_super_admin && !user.is_admin) {
    return <div className="p-8 text-center font-semibold text-[#062056]">Admin Access Required</div>;
  }

  const handlePreview = async (payload) => {
    try {
      const res = await api.post('/admin/email-marketing/preview', payload);
      setPreviewHtml(res.html);
      setPreviewSubject(res.subject);
    } catch (e) {
      notify({ type: 'error', message: e.message || 'Preview failed' });
    }
  };

  const handleTestSend = async (payload) => {
    if (!testEmail.trim()) {
      notify({ type: 'error', message: 'Enter a test recipient email first.' });
      return;
    }
    setBusy(true);
    try {
      const res = await api.post('/admin/email-marketing/test-send', { ...payload, to_email: testEmail.trim() });
      notify({ type: 'success', message: `Test email sent via ${res.provider}.` });
    } catch (e) {
      notify({ type: 'error', message: e.message || 'Test send failed' });
    } finally {
      setBusy(false);
    }
  };

  const handleCreateCampaign = async (e) => {
    e.preventDefault();
    if (!campForm.name.trim() || !campForm.subject.trim() || !campForm.html_body.trim()) {
      notify({ type: 'error', message: 'Campaign name, subject, and body are required.' });
      return;
    }
    setBusy(true);
    try {
      await api.post('/admin/email-marketing/campaigns', {
        ...campForm,
        scheduled_at: campForm.scheduled_at ? new Date(campForm.scheduled_at).toISOString() : null,
      });
      notify({ type: 'success', message: 'Customer email campaign created.' });
      setCampForm((f) => ({ ...f, name: '', subject: '', preheader: '', scheduled_at: '' }));
      await loadOverview();
    } catch (e) {
      notify({ type: 'error', message: e.message || 'Failed creating campaign' });
    } finally {
      setBusy(false);
    }
  };

  const handleSaveTemplate = async (e) => {
    e.preventDefault();
    if (!editingTpl) return;
    setBusy(true);
    try {
      if (editingTpl.id) {
        await api.put(`/admin/email-marketing/templates/${editingTpl.id}`, editingTpl);
      } else {
        await api.post('/admin/email-marketing/templates', editingTpl);
      }
      notify({ type: 'success', message: 'Template saved.' });
      setEditingTpl(null);
      await loadOverview();
    } catch (e) {
      notify({ type: 'error', message: e.message || 'Unable to save template' });
    } finally {
      setBusy(false);
    }
  };

  const prov = data?.provider_status || {};
  const segCounts = data?.segment_counts || {};

  return (
    <div className="min-h-0 flex-1 overflow-y-auto p-8 max-w-7xl mx-auto w-full space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <div className="flex items-center gap-2">
            <RiMailCheckLine className="text-2xl text-[#062056]" />
            <h1 className="text-2xl font-bold text-[#062056]">Email Marketing &amp; Automation</h1>
          </div>
          <p className="text-sm text-slate-600 mt-1">
            Branded customer lifecycle automation, segmented announcements, compliance suppressions, and delivery monitoring.
          </p>
        </div>

        <div className="flex items-center gap-2.5">
          <div
            className={`rounded-xl border px-3 py-1.5 text-xs font-semibold ${
              prov.configured
                ? 'border-emerald-200 bg-emerald-50 text-emerald-800'
                : 'border-amber-200 bg-amber-50 text-amber-800'
            }`}
          >
            Provider: <span className="uppercase">{prov.active_provider || 'smtp'}</span>{' '}
            {prov.configured ? '· Ready' : '· Not Configured'}
          </div>
          <button
            type="button"
            disabled={busy}
            onClick={async () => {
              setBusy(true);
              try {
                const res = await api.post('/admin/email-marketing/process-queue', {});
                notify({ type: 'success', message: `Queue processed: ${res.sent} sent, ${res.retried} retried.` });
                await loadOverview();
              } finally {
                setBusy(false);
              }
            }}
            className="inline-flex items-center gap-1.5 rounded-xl bg-[#062056] px-3.5 py-2 text-xs font-semibold text-white hover:bg-[#0B2F70] disabled:opacity-50"
          >
            <RiRefreshLine /> Process Queue
          </button>
        </div>
      </div>

      {/* Section Tabs */}
      <div className="flex flex-wrap gap-2 border-b border-slate-200 pb-2">
        {[
          { id: 'campaigns', label: 'Campaigns & Segmentation' },
          { id: 'templates', label: 'Branded Lifecycle Templates' },
          { id: 'deliveries', label: 'Delivery Logs' },
          { id: 'suppressions', label: 'Suppressions & Unsubscribes' },
        ].map((t) => (
          <button
            key={t.id}
            type="button"
            onClick={() => setTab(t.id)}
            className={`px-3.5 py-2 rounded-xl text-xs font-semibold ${
              tab === t.id
                ? 'bg-[#062056] text-[#84F500]'
                : 'bg-white border border-slate-200 text-slate-600 hover:bg-slate-50'
            }`}
          >
            {t.label}
          </button>
        ))}
      </div>

      {tab === 'campaigns' && (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
          {/* Composer */}
          <form onSubmit={handleCreateCampaign} className="lg:col-span-5 rounded-2xl border border-slate-200 bg-white p-5 space-y-3 shadow-sm">
            <h2 className="text-sm font-bold text-[#062056]">Create Customer Email Campaign</h2>
            <p className="text-[11px] text-slate-500">
              Marketing sends only to customers who opted in and are not suppressed or unsubscribed.
            </p>
            <div>
              <label className="block text-[11px] font-semibold text-slate-600 mb-1">Campaign Name</label>
              <input
                type="text"
                value={campForm.name}
                onChange={(e) => setCampForm({ ...campForm, name: e.target.value })}
                placeholder="December Product Update"
                className="w-full px-3 py-2 text-xs border border-slate-200 rounded-xl"
              />
            </div>
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="block text-[11px] font-semibold text-slate-600 mb-1">Category</label>
                <select
                  value={campForm.category}
                  onChange={(e) => setCampForm({ ...campForm, category: e.target.value })}
                  className="w-full px-3 py-2 text-xs border border-slate-200 rounded-xl bg-white"
                >
                  <option value="marketing">Marketing / Promo</option>
                  <option value="product_update">Product Update</option>
                  <option value="onboarding">Onboarding</option>
                </select>
              </div>
              <div>
                <label className="block text-[11px] font-semibold text-slate-600 mb-1">Audience Segment</label>
                <select
                  value={campForm.segment}
                  onChange={(e) => setCampForm({ ...campForm, segment: e.target.value })}
                  className="w-full px-3 py-2 text-xs border border-slate-200 rounded-xl bg-white"
                >
                  {SEGMENTS.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.label} ({segCounts[s.id] ?? 0})
                    </option>
                  ))}
                </select>
              </div>
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-slate-600 mb-1">Subject</label>
              <input
                type="text"
                value={campForm.subject}
                onChange={(e) => setCampForm({ ...campForm, subject: e.target.value })}
                placeholder="What is new in sellGym, {{first_name}}"
                className="w-full px-3 py-2 text-xs border border-slate-200 rounded-xl"
              />
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-slate-600 mb-1">HTML Content</label>
              <textarea
                rows={5}
                value={campForm.html_body}
                onChange={(e) => setCampForm({ ...campForm, html_body: e.target.value })}
                className="w-full px-3 py-2 text-xs font-mono border border-slate-200 rounded-xl"
              />
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-slate-600 mb-1">Schedule (optional)</label>
              <input
                type="datetime-local"
                value={campForm.scheduled_at}
                onChange={(e) => setCampForm({ ...campForm, scheduled_at: e.target.value })}
                className="w-full px-3 py-2 text-xs border border-slate-200 rounded-xl"
              />
            </div>
            <div className="flex flex-wrap items-center gap-2 pt-1">
              <button
                type="submit"
                disabled={busy}
                className="px-4 py-2 rounded-xl bg-[#062056] text-white text-xs font-bold hover:bg-[#0B2F70]"
              >
                {campForm.scheduled_at ? 'Schedule Campaign' : 'Save Draft'}
              </button>
              <button
                type="button"
                onClick={() => handlePreview(campForm)}
                className="inline-flex items-center gap-1 px-3 py-2 rounded-xl border border-slate-200 text-xs font-semibold text-slate-700"
              >
                <RiEyeLine /> Preview
              </button>
            </div>
            <div className="pt-2 border-t border-slate-100 flex items-center gap-2">
              <input
                type="email"
                value={testEmail}
                onChange={(e) => setTestEmail(e.target.value)}
                placeholder="Send test email to…"
                className="flex-1 px-3 py-1.5 text-xs border border-slate-200 rounded-lg"
              />
              <button
                type="button"
                disabled={busy}
                onClick={() => handleTestSend(campForm)}
                className="px-3 py-1.5 rounded-lg bg-[#84F500] text-[#062056] text-xs font-bold"
              >
                Send Test
              </button>
            </div>
          </form>

          {/* Campaign History */}
          <div className="lg:col-span-7 rounded-2xl border border-slate-200 bg-white overflow-hidden shadow-sm">
            <div className="px-5 py-3.5 border-b border-slate-200 font-bold text-sm text-[#062056]">
              Campaign History &amp; Delivery Metrics
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="bg-slate-50 text-slate-600">
                  <tr>
                    <th className="px-4 py-2.5">Campaign</th>
                    <th className="px-4 py-2.5">Segment</th>
                    <th className="px-4 py-2.5">Status</th>
                    <th className="px-4 py-2.5">Sent / Target</th>
                    <th className="px-4 py-2.5">Bounce / Unsub</th>
                    <th className="px-4 py-2.5">Action</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {(data?.campaigns || []).map((c) => (
                    <tr key={c.id}>
                      <td className="px-4 py-3">
                        <div className="font-semibold text-[#062056]">{c.name}</div>
                        <div className="text-[11px] text-slate-500 truncate max-w-[200px]">{c.subject}</div>
                      </td>
                      <td className="px-4 py-3">{c.segment}</td>
                      <td className="px-4 py-3 capitalize font-semibold">{c.status}</td>
                      <td className="px-4 py-3">{c.sent_count} / {c.total_targeted}</td>
                      <td className="px-4 py-3">{c.bounce_count} / {c.unsubscribe_count}</td>
                      <td className="px-4 py-3">
                        {(c.status === 'draft' || c.status === 'scheduled') && (
                          <button
                            type="button"
                            disabled={busy}
                            onClick={async () => {
                              setBusy(true);
                              try {
                                const r = await api.post(`/admin/email-marketing/campaigns/${c.id}/send`, {});
                                notify({ type: 'success', message: `Queued ${r.queued} eligible customer(s).` });
                                await loadOverview();
                              } catch (err) {
                                notify({ type: 'error', message: err.message });
                              } finally {
                                setBusy(false);
                              }
                            }}
                            className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-[#062056] text-[#84F500] text-[11px] font-bold"
                          >
                            <RiSendPlane2Line /> Send Now
                          </button>
                        )}
                      </td>
                    </tr>
                  ))}
                  {!loading && (data?.campaigns || []).length === 0 && (
                    <tr><td colSpan={6} className="px-4 py-8 text-center text-slate-400">No marketing campaigns created yet.</td></tr>
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {tab === 'templates' && (
        <div className="space-y-4">
          <div className="flex justify-end">
            <button
              type="button"
              onClick={() =>
                setEditingTpl({
                  name: 'New Branded Template',
                  category: 'marketing',
                  subject: 'Update from sellGym',
                  preheader: '',
                  html_body: '<p>Hi {{first_name}},</p>',
                  text_body: '',
                  is_active: true,
                })
              }
              className="inline-flex items-center gap-1.5 rounded-xl bg-[#062056] px-3.5 py-2 text-xs font-semibold text-white"
            >
              <RiAddLine /> New Template
            </button>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
            {(data?.templates || []).map((t) => (
              <div key={t.id} className="rounded-2xl border border-slate-200 bg-white p-4 space-y-2 shadow-sm">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-bold text-[#062056]">{t.name}</span>
                  <span className="px-2 py-0.5 rounded-full bg-slate-100 text-[10px] font-semibold uppercase text-slate-600">
                    {t.category}
                  </span>
                </div>
                <p className="text-xs text-slate-600 truncate">{t.subject}</p>
                <div className="flex items-center gap-2 pt-1">
                  <button
                    type="button"
                    onClick={() => setEditingTpl({ ...t })}
                    className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-slate-200 text-xs font-semibold"
                  >
                    <RiEditLine /> Edit
                  </button>
                  <button
                    type="button"
                    onClick={() => handlePreview(t)}
                    className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-slate-200 text-xs font-semibold"
                  >
                    <RiEyeLine /> Preview
                  </button>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {tab === 'deliveries' && (
        <div className="rounded-2xl border border-slate-200 bg-white overflow-hidden shadow-sm">
          <table className="w-full text-left text-xs">
            <thead className="bg-slate-50 text-slate-600">
              <tr>
                <th className="px-4 py-3">Recipient</th>
                <th className="px-4 py-3">Event / Subject</th>
                <th className="px-4 py-3">Category</th>
                <th className="px-4 py-3">Provider</th>
                <th className="px-4 py-3">Status</th>
                <th className="px-4 py-3">Error</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {(data?.recent_deliveries || []).map((d) => (
                <tr key={d.id}>
                  <td className="px-4 py-3 font-medium">{d.recipient_email}</td>
                  <td className="px-4 py-3">
                    <div className="font-semibold text-slate-800">{d.subject}</div>
                    <div className="text-[11px] text-slate-400">{d.event_key}</div>
                  </td>
                  <td className="px-4 py-3">{d.category}</td>
                  <td className="px-4 py-3 uppercase">{d.provider}</td>
                  <td className="px-4 py-3 font-semibold capitalize">{d.status}</td>
                  <td className="px-4 py-3 text-red-500 max-w-xs truncate">{d.last_error || '—'}</td>
                </tr>
              ))}
              {(data?.recent_deliveries || []).length === 0 && (
                <tr><td colSpan={6} className="px-4 py-8 text-center text-slate-400">No deliveries logged yet.</td></tr>
              )}
            </tbody>
          </table>
        </div>
      )}

      {tab === 'suppressions' && (
        <div className="rounded-2xl border border-slate-200 bg-white p-5 space-y-4 shadow-sm">
          <div className="flex flex-wrap items-center gap-2">
            <RiShieldLine className="text-[#062056]" />
            <h2 className="text-sm font-bold text-[#062056]">Suppression &amp; Unsubscribe List</h2>
            <div className="ml-auto flex items-center gap-2">
              <input
                type="email"
                value={suppressEmail}
                onChange={(e) => setSuppressEmail(e.target.value)}
                placeholder="Suppress email address…"
                className="px-3 py-1.5 text-xs border border-slate-200 rounded-lg"
              />
              <button
                type="button"
                onClick={async () => {
                  if (!suppressEmail.trim()) return;
                  await api.post('/admin/email-marketing/suppress', { email: suppressEmail.trim(), reason: 'manual' });
                  setSuppressEmail('');
                  await loadOverview();
                }}
                className="px-3 py-1.5 rounded-lg bg-[#062056] text-white text-xs font-semibold"
              >
                Add Suppression
              </button>
            </div>
          </div>
          <table className="w-full text-left text-xs">
            <thead className="bg-slate-50 text-slate-600">
              <tr>
                <th className="px-4 py-2.5">Email</th>
                <th className="px-4 py-2.5">Reason</th>
                <th className="px-4 py-2.5">Source</th>
                <th className="px-4 py-2.5">Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {(data?.suppressions || []).map((s) => (
                <tr key={s.id}>
                  <td className="px-4 py-2.5 font-medium">{s.email}</td>
                  <td className="px-4 py-2.5 capitalize">{s.reason}</td>
                  <td className="px-4 py-2.5 text-slate-500">{s.source}</td>
                  <td className="px-4 py-2.5">
                    <button
                      type="button"
                      onClick={async () => {
                        await api.delete(`/admin/email-marketing/suppress/${s.id}`);
                        await loadOverview();
                      }}
                      className="text-red-600 hover:underline font-semibold"
                    >
                      Remove
                    </button>
                  </td>
                </tr>
              ))}
              {(data?.suppressions || []).length === 0 && (
                <tr><td colSpan={4} className="px-4 py-6 text-center text-slate-400">No suppressed emails.</td></tr>
              )}
            </tbody>
          </table>
        </div>
      )}

      {/* Template Edit Modal */}
      {editingTpl && (
        <div className="fixed inset-0 bg-black/50 flex items-center justify-center z-50 p-4">
          <form onSubmit={handleSaveTemplate} className="bg-white rounded-2xl max-w-lg w-full p-6 space-y-3 shadow-xl">
            <h3 className="text-base font-bold text-[#062056]">
              {editingTpl.id ? `Edit Template: ${editingTpl.name}` : 'Create Branded Template'}
            </h3>
            <input
              type="text"
              value={editingTpl.name}
              onChange={(e) => setEditingTpl({ ...editingTpl, name: e.target.value })}
              className="w-full px-3 py-2 text-xs border border-slate-200 rounded-xl"
              placeholder="Template Name"
            />
            <input
              type="text"
              value={editingTpl.subject}
              onChange={(e) => setEditingTpl({ ...editingTpl, subject: e.target.value })}
              className="w-full px-3 py-2 text-xs border border-slate-200 rounded-xl"
              placeholder="Subject"
            />
            <textarea
              rows={6}
              value={editingTpl.html_body}
              onChange={(e) => setEditingTpl({ ...editingTpl, html_body: e.target.value })}
              className="w-full px-3 py-2 text-xs font-mono border border-slate-200 rounded-xl"
            />
            <div className="flex justify-end gap-2 pt-2">
              <button type="button" onClick={() => setEditingTpl(null)} className="px-3.5 py-2 rounded-xl border text-xs">Cancel</button>
              <button type="submit" disabled={busy} className="px-4 py-2 rounded-xl bg-[#062056] text-white text-xs font-bold">Save Template</button>
            </div>
          </form>
        </div>
      )}

      {/* HTML Preview Modal */}
      {previewHtml && (
        <div className="fixed inset-0 bg-black/50 flex items-center justify-center z-50 p-4" onClick={() => setPreviewHtml('')}>
          <div className="bg-white rounded-2xl max-w-2xl w-full p-5 space-y-3 shadow-xl max-h-[90vh] flex flex-col" onClick={(e) => e.stopPropagation()}>
            <div className="flex items-center justify-between">
              <div className="text-sm font-bold text-[#062056] truncate">Preview: {previewSubject}</div>
              <button type="button" onClick={() => setPreviewHtml('')} className="text-xs font-semibold text-slate-500">Close</button>
            </div>
            <iframe
              title="Email Preview"
              srcDoc={previewHtml}
              sandbox=""
              className="w-full h-[520px] border border-slate-200 rounded-xl"
            />
          </div>
        </div>
      )}
    </div>
  );
}
