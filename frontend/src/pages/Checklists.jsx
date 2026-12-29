import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  RiCheckboxCircleLine,
  RiTimeLine,
  RiAlertLine,
  RiAddLine,
  RiDeleteBinLine,
  RiWhatsappLine,
  RiFileCopyLine,
  RiCheckLine,
  RiCloseLine,
  RiSettings3Line,
  RiMailLine,
} from 'react-icons/ri';
import { api } from '../api';

export default function Checklists() {
  const [workspace, setWorkspace] = useState(null);
  const [tab, setTab] = useState('checklists'); // checklists | templates
  const [board, setBoard] = useState({ summary: {}, items: [] });
  const [clients, setClients] = useState([]);
  const [filters, setFilters] = useState({ status: '', overdue_only: false, q: '' });

  const [showCreate, setShowCreate] = useState(false);
  const [createForm, setCreateForm] = useState({
    lead_id: '',
    preset_key: '',
    title: '',
    due_date: '',
    itemsText: '',
  });
  const [newItemTexts, setNewItemTexts] = useState({});
  const [editingIndustry, setEditingIndustry] = useState(false);
  const [copiedId, setCopiedId] = useState(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);

  const loadAll = useCallback(async () => {
    try {
      const params = new URLSearchParams();
      if (filters.status) params.set('status', filters.status);
      if (filters.overdue_only) params.set('overdue_only', 'true');
      if (filters.q.trim()) params.set('q', filters.q.trim());

      const [ws, bd, cl] = await Promise.all([
        api.get('/crm/workspace'),
        api.get(`/crm/checklists?${params.toString()}`),
        api.get('/crm/clients?limit=200'),
      ]);
      setWorkspace(ws);
      setBoard(bd || { summary: {}, items: [] });
      setClients(cl?.items || []);
      setError('');
    } catch (err) {
      setError(err?.message || 'Could not load workspace checklists');
    }
  }, [filters]);

  useEffect(() => {
    loadAll();
  }, [loadAll]);

  const handleChangeIndustry = async (industryKey) => {
    setBusy(true);
    try {
      const res = await api.put('/crm/workspace', { industry: industryKey });
      setWorkspace(res);
      setEditingIndustry(false);
      setNotice(`Workspace mode switched to ${res.preset.name}.`);
      setCreateForm((prev) => ({ ...prev, preset_key: '', title: '', itemsText: '' }));
    } catch (err) {
      setError(err?.message || 'Failed to update industry mode');
    } finally {
      setBusy(false);
    }
  };

  const applyStarterPreset = (sc) => {
    setCreateForm((prev) => ({
      ...prev,
      preset_key: sc.key,
      title: sc.title,
      itemsText: (sc.items || []).join('\n'),
    }));
  };

  const handleCreateChecklist = async (e) => {
    e.preventDefault();
    if (!createForm.lead_id) {
      setError('Select a client first.');
      return;
    }
    const items = createForm.itemsText
      .split('\n')
      .map((s) => s.trim())
      .filter(Boolean);
    setBusy(true);
    try {
      await api.post('/crm/checklists', {
        lead_id: Number(createForm.lead_id),
        preset_key: createForm.preset_key || null,
        title: createForm.title.trim() || undefined,
        due_date: createForm.due_date || null,
        items,
      });
      setShowCreate(false);
      setCreateForm({ lead_id: '', preset_key: '', title: '', due_date: '', itemsText: '' });
      setNotice('Checklist created.');
      await loadAll();
    } catch (err) {
      setError(err?.message || 'Could not create checklist');
    } finally {
      setBusy(false);
    }
  };

  const handleToggleItem = async (ccId, itemId, nextStatus) => {
    try {
      await api.patch(`/crm/checklists/${ccId}/items/${itemId}`, { status: nextStatus });
      await loadAll();
    } catch (err) {
      setError(err?.message || 'Could not update item');
    }
  };

  const handleAddItem = async (ccId) => {
    const label = (newItemTexts[ccId] || '').trim();
    if (!label) return;
    try {
      await api.post(`/crm/checklists/${ccId}/items`, { label });
      setNewItemTexts((prev) => ({ ...prev, [ccId]: '' }));
      await loadAll();
    } catch (err) {
      setError(err?.message || 'Could not add item');
    }
  };

  const handleDeleteChecklist = async (ccId) => {
    try {
      await api.del(`/crm/checklists/${ccId}`);
      await loadAll();
    } catch (err) {
      setError(err?.message || 'Could not delete checklist');
    }
  };

  const copyText = async (id, text) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedId(id);
      setTimeout(() => setCopiedId(null), 1800);
    } catch {
      setError('Could not copy to clipboard');
    }
  };

  const preset = workspace?.preset;
  const labels = preset?.labels || {
    clients: 'Clients',
    checklists: 'Document Checklists',
    missing_items: 'Missing Items',
    due_dates: 'Deadlines',
    new_checklist: 'New Checklist',
  };
  const summary = board.summary || {};
  const availableIndustries = workspace?.available_industries || [];

  return (
    <div className="min-h-0 flex-1 overflow-y-auto overflow-x-hidden w-full">
      <div className="max-w-7xl mx-auto p-4 sm:p-6 lg:p-8 pb-24 sm:pb-12 space-y-6">
        {/* Hero */}
        <div className="rounded-2xl bg-gradient-to-r from-[#062056] via-[#0B2F70] to-[#0A2558] text-white p-5 sm:p-6 shadow-sm">
          <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4">
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2 mb-2">
                <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-white/15 text-[#84F500] text-xs font-semibold">
                  <RiCheckboxCircleLine size={14} /> {preset?.short_name || 'Workspace'} MODE
                </span>
                <button
                  type="button"
                  onClick={() => setEditingIndustry((v) => !v)}
                  className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-white/10 hover:bg-white/20 text-[11px] font-medium text-slate-100"
                >
                  <RiSettings3Line size={13} /> Change Business Role
                </button>
              </div>
              <h1 className="text-2xl sm:text-3xl font-bold tracking-tight">{labels.checklists}</h1>
              <p className="text-slate-200 text-xs sm:text-sm mt-1 max-w-2xl leading-relaxed">
                {preset?.description || 'Track pending vs. received items per client and send reminders until complete.'}
              </p>
            </div>
            <div className="flex flex-wrap gap-2 shrink-0">
              <button
                type="button"
                onClick={() => setTab('checklists')}
                className={`px-3.5 py-2 rounded-xl text-xs sm:text-sm font-semibold ${
                  tab === 'checklists' ? 'bg-[#84F500] text-[#062056]' : 'bg-white/10 text-white hover:bg-white/20'
                }`}
              >
                {labels.checklists} ({summary.total ?? 0})
              </button>
              <button
                type="button"
                onClick={() => setTab('templates')}
                className={`px-3.5 py-2 rounded-xl text-xs sm:text-sm font-semibold ${
                  tab === 'templates' ? 'bg-[#84F500] text-[#062056]' : 'bg-white/10 text-white hover:bg-white/20'
                }`}
              >
                Templates ({preset?.templates?.length ?? 0})
              </button>
              <button
                type="button"
                onClick={() => setShowCreate(true)}
                className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-emerald-500 hover:bg-emerald-600 text-white text-xs sm:text-sm font-semibold"
              >
                <RiAddLine size={16} /> {labels.new_checklist}
              </button>
            </div>
          </div>
        </div>

        {/* Role Switcher Panel */}
        {editingIndustry && (
          <div className="bg-white rounded-xl border border-slate-200 p-4 sm:p-5 shadow-sm space-y-3">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold text-slate-900">Choose Your Business Role (One Shared Core Engine)</h2>
              <button type="button" onClick={() => setEditingIndustry(false)} className="p-1"><RiCloseLine size={16} /></button>
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
              {availableIndustries.map((ind) => {
                const active = workspace?.industry === ind.key;
                return (
                  <button
                    key={ind.key}
                    type="button"
                    disabled={busy}
                    onClick={() => handleChangeIndustry(ind.key)}
                    className={`text-left p-3.5 rounded-xl border transition space-y-1 ${
                      active ? 'border-emerald-500 bg-emerald-50' : 'border-slate-200 hover:border-slate-400'
                    }`}
                  >
                    <div className="text-sm font-semibold text-slate-900">{ind.name}</div>
                    <div className="text-[11px] text-slate-500 leading-snug">{ind.description}</div>
                  </button>
                );
              })}
            </div>
          </div>
        )}

        {preset?.compliance_note && (
          <div className="px-4 py-2.5 rounded-xl bg-sky-50 border border-sky-200 text-sky-900 text-xs">
            <strong>Safety note:</strong> {preset.compliance_note}
          </div>
        )}

        {notice && (
          <div className="flex items-center justify-between px-4 py-2.5 rounded-xl bg-emerald-50 border border-emerald-200 text-emerald-900 text-xs">
            <span>{notice}</span>
            <button type="button" onClick={() => setNotice('')}><RiCloseLine size={15} /></button>
          </div>
        )}
        {error && (
          <div className="flex items-center justify-between px-4 py-2.5 rounded-xl bg-rose-50 border border-rose-200 text-rose-800 text-xs">
            <span>{error}</span>
            <button type="button" onClick={() => setError('')}><RiCloseLine size={15} /></button>
          </div>
        )}

        {/* TAB 1: CHECKLISTS */}
        {tab === 'checklists' && (
          <div className="space-y-5">
            {/* Summary KPIs */}
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
              {[
                ['Open Checklists', summary.open ?? 0, 'text-[#062056]'],
                [labels.missing_items, summary.pending_items ?? 0, 'text-amber-700'],
                ['Overdue', summary.overdue ?? 0, 'text-rose-700'],
                ['Completed', summary.completed ?? 0, 'text-emerald-700'],
              ].map(([lbl, val, cls]) => (
                <div key={lbl} className="bg-white rounded-xl border border-slate-200 p-4 shadow-sm">
                  <div className="text-xs font-semibold text-slate-500">{lbl}</div>
                  <div className={`text-2xl font-bold tabular-nums mt-0.5 ${cls}`}>{val}</div>
                </div>
              ))}
            </div>

            {/* Filters */}
            <div className="bg-white rounded-xl border border-slate-200 p-3.5 shadow-sm flex flex-wrap items-center gap-3 text-xs">
              <input
                type="text"
                placeholder="Search client, title, category..."
                value={filters.q}
                onChange={(e) => setFilters({ ...filters, q: e.target.value })}
                className="flex-1 min-w-[200px] px-3 py-2 rounded-lg border border-slate-300 text-xs"
              />
              <select
                value={filters.status}
                onChange={(e) => setFilters({ ...filters, status: e.target.value })}
                className="px-3 py-2 rounded-lg border border-slate-300 text-xs"
              >
                <option value="">All Statuses</option>
                <option value="open">Open</option>
                <option value="completed">Completed</option>
              </select>
              <label className="flex items-center gap-1.5 text-slate-700 font-medium cursor-pointer">
                <input
                  type="checkbox"
                  checked={filters.overdue_only}
                  onChange={(e) => setFilters({ ...filters, overdue_only: e.target.checked })}
                />
                Overdue only
              </label>
            </div>

            {/* Checklist Cards */}
            {(board.items || []).length === 0 ? (
              <div className="bg-white rounded-xl border border-slate-200 p-10 text-center space-y-3">
                <p className="text-sm text-slate-600">No checklists yet. Create one from a starter preset in 10 seconds.</p>
                <button
                  type="button"
                  onClick={() => setShowCreate(true)}
                  className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg bg-[#062056] text-white text-xs font-semibold"
                >
                  <RiAddLine size={15} /> {labels.new_checklist}
                </button>
              </div>
            ) : (
              <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                {board.items.map((cc) => {
                  const doneCount = cc.received_count + cc.waived_count;
                  const pct = cc.total_items > 0 ? Math.round((doneCount / cc.total_items) * 100) : 0;
                  return (
                    <div key={cc.id} className="bg-white rounded-xl border border-slate-200 p-4 sm:p-5 shadow-sm space-y-3.5 min-w-0">
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0">
                          <div className="flex flex-wrap items-center gap-2">
                            <h3 className="font-bold text-slate-900 text-sm sm:text-base break-words">{cc.title}</h3>
                            {cc.overdue && (
                              <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-rose-100 text-rose-800 text-[10px] font-semibold">
                                <RiAlertLine size={11} /> Overdue
                              </span>
                            )}
                            {cc.status === 'completed' && (
                              <span className="px-2 py-0.5 rounded-full bg-emerald-100 text-emerald-800 text-[10px] font-semibold">
                                Completed
                              </span>
                            )}
                          </div>
                          <div className="text-xs text-slate-500 mt-0.5">
                            <Link to={`/leads/${cc.lead_id}`} className="text-[#0B2F70] font-semibold hover:underline">
                              {cc.client_name}
                            </Link>
                            {cc.client_company && ` · ${cc.client_company}`}
                            {cc.due_date && (
                              <span className="ml-2 inline-flex items-center gap-1">
                                <RiTimeLine size={12} /> Due {cc.due_date}
                              </span>
                            )}
                          </div>
                        </div>
                        <button
                          type="button"
                          onClick={() => handleDeleteChecklist(cc.id)}
                          title="Delete checklist"
                          className="p-1 text-slate-400 hover:text-rose-600 shrink-0"
                        >
                          <RiDeleteBinLine size={16} />
                        </button>
                      </div>

                      {/* Progress Bar */}
                      <div className="space-y-1">
                        <div className="flex justify-between text-[11px] text-slate-500">
                          <span>{cc.pending_count} pending · {cc.received_count} received{cc.waived_count ? ` · ${cc.waived_count} waived` : ''}</span>
                          <span className="font-semibold tabular-nums">{pct}%</span>
                        </div>
                        <div className="h-2 rounded-full bg-slate-100 overflow-hidden">
                          <div className={`h-full rounded-full transition-all ${pct === 100 ? 'bg-emerald-500' : 'bg-[#0B2F70]'}`} style={{ width: `${pct}%` }} />
                        </div>
                      </div>

                      {/* Items */}
                      <ul className="space-y-1.5">
                        {cc.items.map((it) => (
                          <li key={it.id} className="flex flex-wrap items-center justify-between gap-2 p-2 rounded-lg bg-slate-50 border border-slate-100 text-xs">
                            <span className={`min-w-0 break-words ${it.status !== 'pending' ? 'line-through text-slate-400' : 'text-slate-800 font-medium'}`}>
                              {it.label}
                            </span>
                            <div className="flex gap-1 shrink-0">
                              {['pending', 'received', 'waived'].map((st) => (
                                <button
                                  key={st}
                                  type="button"
                                  onClick={() => handleToggleItem(cc.id, it.id, st)}
                                  className={`px-2 py-0.5 rounded text-[10px] font-semibold capitalize border transition ${
                                    it.status === st
                                      ? st === 'received'
                                        ? 'bg-emerald-600 border-emerald-600 text-white'
                                        : st === 'waived'
                                        ? 'bg-slate-500 border-slate-500 text-white'
                                        : 'bg-amber-500 border-amber-500 text-white'
                                      : 'bg-white border-slate-200 text-slate-500 hover:bg-slate-100'
                                  }`}
                                >
                                  {st}
                                </button>
                              ))}
                            </div>
                          </li>
                        ))}
                      </ul>

                      {/* Inline add item */}
                      <div className="flex gap-2">
                        <input
                          type="text"
                          value={newItemTexts[cc.id] || ''}
                          onChange={(e) => setNewItemTexts((p) => ({ ...p, [cc.id]: e.target.value }))}
                          onKeyDown={(e) => { if (e.key === 'Enter') handleAddItem(cc.id); }}
                          placeholder="Add checklist item..."
                          className="flex-1 px-2.5 py-1.5 rounded-lg border border-slate-300 text-xs"
                        />
                        <button
                          type="button"
                          onClick={() => handleAddItem(cc.id)}
                          className="px-3 py-1.5 rounded-lg border border-slate-300 text-xs font-semibold text-slate-700 hover:bg-slate-50"
                        >
                          + Add
                        </button>
                      </div>

                      {/* Reminder Actions */}
                      <div className="flex flex-wrap gap-2 pt-2 border-t border-slate-100">
                        {cc.whatsapp_url ? (
                          <a
                            href={cc.whatsapp_url}
                            target="_blank"
                            rel="noreferrer"
                            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-semibold no-underline hover:no-underline"
                          >
                            <RiWhatsappLine size={14} /> Remind on WhatsApp
                          </a>
                        ) : (
                          <Link
                            to={`/leads/${cc.lead_id}`}
                            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-slate-300 text-slate-600 text-xs font-medium no-underline hover:no-underline"
                          >
                            <RiWhatsappLine size={14} /> Add phone for WhatsApp
                          </Link>
                        )}
                        <button
                          type="button"
                          onClick={() => copyText(`em-${cc.id}`, `Subject: ${cc.email_reminder.subject}\n\n${cc.email_reminder.body}`)}
                          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-slate-300 text-slate-700 text-xs font-semibold hover:bg-slate-50"
                        >
                          {copiedId === `em-${cc.id}` ? <RiCheckLine size={14} className="text-emerald-600" /> : <RiMailLine size={14} />}
                          {copiedId === `em-${cc.id}` ? 'Copied Email!' : 'Copy Email Reminder'}
                        </button>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        )}

        {/* TAB 2: EDITABLE STARTER TEMPLATES */}
        {tab === 'templates' && (
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            {(preset?.templates || []).map((tpl) => (
              <div key={tpl.key} className="bg-white rounded-xl border border-slate-200 p-5 shadow-sm space-y-3">
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <span className="px-2 py-0.5 rounded bg-slate-100 text-slate-600 text-[10px] font-semibold uppercase">
                      {tpl.category}
                    </span>
                    <h3 className="font-bold text-slate-900 mt-1">{tpl.title}</h3>
                  </div>
                  <button
                    type="button"
                    onClick={() => copyText(`tpl-${tpl.key}`, `Subject: ${tpl.subject}\n\n${tpl.body}`)}
                    className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg border border-slate-300 text-xs font-semibold text-slate-700 hover:bg-slate-50 shrink-0"
                  >
                    {copiedId === `tpl-${tpl.key}` ? <RiCheckLine size={14} className="text-emerald-600" /> : <RiFileCopyLine size={14} />}
                    {copiedId === `tpl-${tpl.key}` ? 'Copied!' : 'Copy'}
                  </button>
                </div>
                <div className="text-xs font-semibold text-slate-700 bg-slate-50 border border-slate-200 rounded-lg px-3 py-2">
                  Subject: {tpl.subject}
                </div>
                <pre className="text-xs text-slate-700 bg-slate-50 border border-slate-100 rounded-lg p-3 whitespace-pre-wrap font-sans leading-relaxed">
                  {tpl.body}
                </pre>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Create Checklist Modal */}
      {showCreate && (
        <div
          className="fixed inset-0 z-50 bg-slate-900/50 flex items-center justify-center p-4"
          onClick={() => setShowCreate(false)}
        >
          <form
            onSubmit={handleCreateChecklist}
            onClick={(e) => e.stopPropagation()}
            className="w-full max-w-lg max-h-[90dvh] overflow-y-auto bg-white rounded-2xl p-5 sm:p-6 shadow-xl space-y-4"
          >
            <div className="flex items-center justify-between">
              <h2 className="text-lg font-bold text-slate-900">{labels.new_checklist}</h2>
              <button type="button" onClick={() => setShowCreate(false)} className="p-1"><RiCloseLine size={18} /></button>
            </div>

            {preset?.starter_checklists?.length > 0 && (
              <div className="space-y-1.5">
                <div className="text-xs font-semibold text-slate-600">Quick Starters ({preset.short_name})</div>
                <div className="flex flex-wrap gap-2">
                  {preset.starter_checklists.map((sc) => (
                    <button
                      key={sc.key}
                      type="button"
                      onClick={() => applyStarterPreset(sc)}
                      className={`px-2.5 py-1 rounded-lg border text-xs font-medium ${
                        createForm.preset_key === sc.key
                          ? 'bg-emerald-50 border-emerald-500 text-emerald-800'
                          : 'bg-slate-50 border-slate-200 text-slate-700 hover:bg-slate-100'
                      }`}
                    >
                      {sc.title}
                    </button>
                  ))}
                </div>
              </div>
            )}

            <div>
              <label className="block text-xs font-semibold text-slate-700 mb-1">{labels.clients} *</label>
              <select
                required
                value={createForm.lead_id}
                onChange={(e) => setCreateForm({ ...createForm, lead_id: e.target.value })}
                className="w-full px-3 py-2 rounded-lg border border-slate-300 text-sm"
              >
                <option value="">Select client...</option>
                {clients.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name || c.email} {c.company ? `(${c.company})` : ''}
                  </option>
                ))}
              </select>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label className="block text-xs font-semibold text-slate-700 mb-1">Checklist Title *</label>
                <input
                  type="text"
                  required
                  value={createForm.title}
                  onChange={(e) => setCreateForm({ ...createForm, title: e.target.value })}
                  placeholder="e.g. GST Monthly Return"
                  className="w-full px-3 py-2 rounded-lg border border-slate-300 text-sm"
                />
              </div>
              <div>
                <label className="block text-xs font-semibold text-slate-700 mb-1">Due Date</label>
                <input
                  type="date"
                  value={createForm.due_date}
                  onChange={(e) => setCreateForm({ ...createForm, due_date: e.target.value })}
                  className="w-full px-3 py-2 rounded-lg border border-slate-300 text-sm"
                />
              </div>
            </div>

            <div>
              <label className="block text-xs font-semibold text-slate-700 mb-1">
                Items <span className="font-normal text-slate-400">(one per line)</span>
              </label>
              <textarea
                rows={4}
                value={createForm.itemsText}
                onChange={(e) => setCreateForm({ ...createForm, itemsText: e.target.value })}
                placeholder="Sales register&#10;Purchase bills&#10;Bank statement"
                className="w-full px-3 py-2 rounded-lg border border-slate-300 text-sm"
              />
            </div>

            <div className="flex justify-end gap-2 pt-2">
              <button type="button" onClick={() => setShowCreate(false)} className="px-4 py-2 rounded-lg border border-slate-300 text-sm">
                Cancel
              </button>
              <button type="submit" disabled={busy} className="px-4 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white text-sm font-semibold disabled:opacity-60">
                Create Checklist
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}
