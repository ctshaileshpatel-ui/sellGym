import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  RiPaletteLine,
  RiSaveLine,
  RiDeleteBinLine,
  RiFileCopyLine,
  RiCheckLine,
  RiSendPlaneLine,
  RiComputerLine,
  RiSmartphoneLine,
  RiCodeLine,
  RiEyeLine,
  RiCloseLine,
  RiAddLine,
  RiBookmarkLine,
  RiAlertLine,
  RiRefreshLine,
} from 'react-icons/ri';
import { api } from '../api';

const MERGE_TAGS = [
  '{{name}}',
  '{{company}}',
  '{{due_date}}',
  '{{renewal_date}}',
  '{{pending_items}}',
  '{{checklist_title}}',
];

const EMPTY_FIELDS = {
  brand_name: 'Your Company',
  logo_url: '',
  website_url: '',
  primary_color: '#062056',
  accent_color: '#10B981',
  bg_color: '#F8FAFC',
  text_color: '#1E293B',
  subject: '',
  heading: '',
  body: '',
  cta_label: '',
  cta_url: '',
  signature_name: 'Your Team',
  footer_text: '',
};

export default function TemplateLibrary() {
  const [library, setLibrary] = useState({ starters: [], saved: [], categories: [], sample_data: {} });
  const [activeCategory, setActiveCategory] = useState('All');
  const [searchQuery, setSearchQuery] = useState('');
  const [selectedTitle, setSelectedTitle] = useState('');
  const [selectedBaseKey, setSelectedBaseKey] = useState(null);
  const [editingSavedId, setEditingSavedId] = useState(null);
  const [editingSavedCategory, setEditingSavedCategory] = useState('Custom');
  const [fields, setFields] = useState(EMPTY_FIELDS);

  const [preview, setPreview] = useState({ subject: '', html: '', plain_text: '' });
  const [previewMode, setPreviewMode] = useState('desktop'); // desktop | mobile
  const [sampleMode, setSampleMode] = useState(true);
  const [rendering, setRendering] = useState(false);

  const [saveTitle, setSaveTitle] = useState('');
  const [showSaveModal, setShowSaveModal] = useState(false);

  const [showCampaignModal, setShowCampaignModal] = useState(false);
  const [campaigns, setCampaigns] = useState([]);
  const [targetCampaignId, setTargetCampaignId] = useState('');
  const [waitDays, setWaitDays] = useState(0);

  const [copiedType, setCopiedType] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [loading, setLoading] = useState(true);

  const bodyRef = useRef(null);
  const renderTimerRef = useRef(null);

  const selectTemplate = useCallback((tpl, { isSaved = false } = {}) => {
    setSelectedTitle(tpl.title || 'Untitled Template');
    setEditingSavedId(isSaved ? tpl.id : null);
    setEditingSavedCategory(tpl.category || 'Custom');
    setSelectedBaseKey(isSaved ? tpl.base_template_key || null : tpl.key || null);
    setSaveTitle(isSaved ? tpl.title : `${tpl.title} (My Brand)`);
    setFields({
      ...EMPTY_FIELDS,
      ...(isSaved ? tpl.fields : tpl.defaults),
    });
    setNotice('');
    setError('');
  }, []);

  const loadLibrary = useCallback(async (preserveSelection = false) => {
    try {
      const data = await api.get('/crm/template-library');
      const normalized = {
        starters: data?.starters || [],
        saved: data?.saved || [],
        categories: data?.categories || [],
        sample_data: data?.sample_data || {},
      };
      setLibrary(normalized);
      if (!preserveSelection && normalized.starters.length > 0) {
        selectTemplate(normalized.starters[0], { isSaved: false });
      }
      setError('');
    } catch (err) {
      setError(err?.message || 'Could not load template library');
    } finally {
      setLoading(false);
    }
  }, [selectTemplate]);

  useEffect(() => {
    loadLibrary(false);
  }, [loadLibrary]);

  // Debounced deterministic server render for live iframe preview
  useEffect(() => {
    if (!fields.subject && !fields.body && !fields.heading) return undefined;
    if (renderTimerRef.current) clearTimeout(renderTimerRef.current);
    renderTimerRef.current = setTimeout(async () => {
      setRendering(true);
      try {
        const res = await api.post('/crm/template-library/render', {
          fields,
          sample_mode: sampleMode,
        });
        setPreview({
          subject: res?.subject || '',
          html: res?.html || '',
          plain_text: res?.plain_text || '',
        });
      } catch (err) {
        setError(err?.message || 'Could not render preview');
      } finally {
        setRendering(false);
      }
    }, 180);
    return () => {
      if (renderTimerRef.current) clearTimeout(renderTimerRef.current);
    };
  }, [fields, sampleMode]);

  const categories = useMemo(
    () => ['All', ...library.categories, 'My Saved'],
    [library.categories]
  );

  const visibleStarters = useMemo(() => {
    if (activeCategory === 'My Saved') return [];
    const q = searchQuery.trim().toLowerCase();
    return library.starters.filter((t) => {
      const catMatch = activeCategory === 'All' || t.category === activeCategory;
      const qMatch =
        !q ||
        t.title.toLowerCase().includes(q) ||
        t.category.toLowerCase().includes(q) ||
        (t.defaults?.subject || '').toLowerCase().includes(q);
      return catMatch && qMatch;
    });
  }, [library.starters, activeCategory, searchQuery]);

  const visibleSaved = useMemo(() => {
    if (activeCategory !== 'All' && activeCategory !== 'My Saved') return [];
    const q = searchQuery.trim().toLowerCase();
    return library.saved.filter((t) => {
      if (!q) return true;
      return (
        t.title.toLowerCase().includes(q) ||
        (t.category || '').toLowerCase().includes(q) ||
        (t.fields?.subject || '').toLowerCase().includes(q)
      );
    });
  }, [library.saved, activeCategory, searchQuery]);

  const updateField = (key, value) => {
    setFields((prev) => ({ ...prev, [key]: value }));
  };

  const insertMergeTag = (tag) => {
    const el = bodyRef.current;
    if (!el) {
      updateField('body', `${fields.body}${fields.body ? ' ' : ''}${tag}`);
      return;
    }
    const start = el.selectionStart ?? fields.body.length;
    const end = el.selectionEnd ?? fields.body.length;
    const nextBody = fields.body.slice(0, start) + tag + fields.body.slice(end);
    updateField('body', nextBody);
    requestAnimationFrame(() => {
      el.focus();
      const pos = start + tag.length;
      el.setSelectionRange(pos, pos);
    });
  };

  const handleSaveTemplate = async (e) => {
    e?.preventDefault();
    const title = saveTitle.trim();
    if (!title) {
      setError('Enter a name for your saved template.');
      return;
    }
    setBusy(true);
    setError('');
    try {
      let saved;
      if (editingSavedId) {
        saved = await api.put(`/crm/template-library/saved/${editingSavedId}`, {
          title,
          category: editingSavedCategory || 'Custom',
          fields,
        });
        setNotice(`Updated "${saved.title}".`);
      } else {
        saved = await api.post('/crm/template-library/saved', {
          title,
          category: editingSavedCategory || 'Custom',
          base_template_key: selectedBaseKey,
          fields,
        });
        setEditingSavedId(saved.id);
        setNotice(`Saved "${saved.title}" to your library.`);
      }
      setSelectedTitle(saved.title);
      setShowSaveModal(false);
      await loadLibrary(true);
    } catch (err) {
      setError(err?.message || 'Could not save template');
    } finally {
      setBusy(false);
    }
  };

  const handleSaveAsNew = () => {
    setEditingSavedId(null);
    setSaveTitle(selectedTitle ? `${selectedTitle} (Copy)` : 'My Custom Template');
    setShowSaveModal(true);
  };

  const handleDeleteSaved = async (tpl) => {
    if (!window.confirm(`Delete saved template "${tpl.title}"?`)) return;
    setBusy(true);
    try {
      await api.delete(`/crm/template-library/saved/${tpl.id}`);
      if (editingSavedId === tpl.id) {
        setEditingSavedId(null);
        if (library.starters.length > 0) selectTemplate(library.starters[0]);
      }
      setNotice(`Deleted "${tpl.title}".`);
      await loadLibrary(true);
    } catch (err) {
      setError(err?.message || 'Could not delete template');
    } finally {
      setBusy(false);
    }
  };

  const handleCopy = async (type) => {
    const content = type === 'html' ? preview.html : preview.plain_text;
    if (!content) return;
    try {
      await navigator.clipboard.writeText(content);
      setCopiedType(type);
      setTimeout(() => setCopiedType(''), 2000);
    } catch {
      setError('Clipboard copy failed in this browser context.');
    }
  };

  const openCampaignModal = async () => {
    setError('');
    setShowCampaignModal(true);
    try {
      const camps = await api.get('/campaigns');
      const list = Array.isArray(camps) ? camps : camps?.items || [];
      setCampaigns(list);
      if (list.length > 0 && !targetCampaignId) {
        setTargetCampaignId(String(list[0].id));
      }
    } catch (err) {
      setError(err?.message || 'Could not load campaigns');
    }
  };

  const handleApplyToCampaign = async (e) => {
    e.preventDefault();
    if (!targetCampaignId) {
      setError('Select a campaign first.');
      return;
    }
    setBusy(true);
    setError('');
    try {
      const res = await api.post('/crm/template-library/apply-to-campaign', {
        campaign_id: Number(targetCampaignId),
        fields,
        wait_days_after_previous: Number(waitDays) || 0,
      });
      setShowCampaignModal(false);
      const campaignName =
        campaigns.find((c) => String(c.id) === String(targetCampaignId))?.name ||
        `#${res.campaign_id}`;
      setNotice(
        res.reapproval_required
          ? `Added as step ${res.position + 1} in "${campaignName}". Because this campaign was already approved/active, it has been paused and requires re-approval before sending.`
          : `Added as step ${res.position + 1} in "${campaignName}" with merge tags preserved.`
      );
    } catch (err) {
      setError(err?.message || 'Could not insert template into campaign');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="min-h-0 flex-1 overflow-y-auto overflow-x-hidden w-full bg-slate-50 dark:bg-slate-950">
      <div className="max-w-7xl mx-auto p-4 sm:p-6 lg:p-8 pb-24 sm:pb-12 space-y-6">
        {/* Header */}
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
          <div>
            <div className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-semibold bg-emerald-100 text-emerald-800 dark:bg-emerald-900/40 dark:text-emerald-300 mb-2">
              <RiPaletteLine size={14} />
              100% Editable · Branded HTML &amp; Plain Text
            </div>
            <h1 className="text-2xl sm:text-3xl font-bold text-slate-900 dark:text-white tracking-tight">
              Festival &amp; Stay-in-Touch Templates
            </h1>
            <p className="text-sm text-slate-600 dark:text-slate-400 mt-1">
              Customize logos, colors, copy, and buttons with zero locked text — preview live and insert straight into any campaign sequence.
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2 shrink-0">
            <button
              type="button"
              onClick={handleSaveAsNew}
              className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl border border-slate-300 dark:border-slate-700 bg-white dark:bg-slate-900 text-sm font-medium text-slate-700 dark:text-slate-200 hover:bg-slate-100 dark:hover:bg-slate-800"
            >
              <RiAddLine size={16} />
              Save As Copy
            </button>
            <button
              type="button"
              onClick={() => (editingSavedId ? handleSaveTemplate() : setShowSaveModal(true))}
              disabled={busy}
              className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-slate-900 dark:bg-slate-100 text-white dark:text-slate-900 text-sm font-semibold hover:opacity-90 disabled:opacity-50"
            >
              <RiSaveLine size={16} />
              {editingSavedId ? 'Update Saved' : 'Save My Template'}
            </button>
            <button
              type="button"
              onClick={openCampaignModal}
              className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-emerald-600 text-white text-sm font-semibold hover:bg-emerald-700 shadow-sm"
            >
              <RiSendPlaneLine size={16} />
              Use in Campaign
            </button>
          </div>
        </div>

        {/* Alerts */}
        {error && (
          <div className="flex items-start gap-2.5 p-3.5 rounded-xl bg-rose-50 border border-rose-200 text-rose-800 dark:bg-rose-950/50 dark:border-rose-800 dark:text-rose-200 text-sm">
            <RiAlertLine className="shrink-0 mt-0.5" size={18} />
            <div className="flex-1">{error}</div>
            <button type="button" onClick={() => setError('')} aria-label="Dismiss error">
              <RiCloseLine size={18} />
            </button>
          </div>
        )}
        {notice && (
          <div className="flex items-start gap-2.5 p-3.5 rounded-xl bg-emerald-50 border border-emerald-200 text-emerald-800 dark:bg-emerald-950/50 dark:border-emerald-800 dark:text-emerald-200 text-sm">
            <RiCheckLine className="shrink-0 mt-0.5" size={18} />
            <div className="flex-1">{notice}</div>
            <button type="button" onClick={() => setNotice('')} aria-label="Dismiss notice">
              <RiCloseLine size={18} />
            </button>
          </div>
        )}

        {/* Filter bar */}
        <div className="flex flex-col md:flex-row md:items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2">
            {categories.map((cat) => {
              const active = activeCategory === cat;
              const count =
                cat === 'My Saved'
                  ? library.saved.length
                  : cat === 'All'
                  ? library.starters.length + library.saved.length
                  : library.starters.filter((t) => t.category === cat).length;
              return (
                <button
                  key={cat}
                  type="button"
                  onClick={() => setActiveCategory(cat)}
                  className={`px-3 py-1.5 rounded-full text-xs font-semibold transition border ${
                    active
                      ? 'bg-[#062056] text-white border-[#062056] dark:bg-emerald-500 dark:text-slate-950 dark:border-emerald-500'
                      : 'bg-white dark:bg-slate-900 text-slate-600 dark:text-slate-300 border-slate-200 dark:border-slate-700 hover:border-slate-400'
                  }`}
                >
                  {cat} <span className="opacity-75">({count})</span>
                </button>
              );
            })}
          </div>
          <input
            type="text"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            placeholder="Search Diwali, renewal, recall..."
            className="w-full md:w-64 px-3.5 py-2 rounded-xl border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-900 text-sm text-slate-900 dark:text-white focus:outline-none focus:ring-2 focus:ring-emerald-500"
          />
        </div>

        {/* Template strip */}
        {loading ? (
          <div className="text-sm text-slate-500 py-6">Loading templates…</div>
        ) : (
          <div className="space-y-4">
            {visibleSaved.length > 0 && (
              <div>
                <h2 className="text-xs font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400 mb-2 flex items-center gap-1.5">
                  <RiBookmarkLine size={14} /> My Saved Branded Templates
                </h2>
                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
                  {visibleSaved.map((tpl) => {
                    const isSelected = editingSavedId === tpl.id;
                    return (
                      <div
                        key={`saved-${tpl.id}`}
                        className={`group rounded-xl border p-3 transition bg-white dark:bg-slate-900 ${
                          isSelected
                            ? 'border-emerald-500 ring-2 ring-emerald-500/20'
                            : 'border-slate-200 dark:border-slate-800 hover:border-slate-300 dark:hover:border-slate-700'
                        }`}
                      >
                        <button
                          type="button"
                          onClick={() => selectTemplate(tpl, { isSaved: true })}
                          className="w-full text-left"
                        >
                          <div className="flex items-center justify-between gap-2 mb-1.5">
                            <span className="text-[11px] font-semibold px-2 py-0.5 rounded-full bg-indigo-100 text-indigo-800 dark:bg-indigo-900/40 dark:text-indigo-300">
                              Saved · {tpl.category}
                            </span>
                            <div className="flex items-center gap-1">
                              <span
                                className="w-3 h-3 rounded-full border border-black/10"
                                style={{ backgroundColor: tpl.fields?.primary_color || '#062056' }}
                              />
                              <span
                                className="w-3 h-3 rounded-full border border-black/10"
                                style={{ backgroundColor: tpl.fields?.accent_color || '#10B981' }}
                              />
                            </div>
                          </div>
                          <div className="text-sm font-semibold text-slate-900 dark:text-white truncate">
                            {tpl.title}
                          </div>
                          <div className="text-xs text-slate-500 dark:text-slate-400 truncate mt-0.5">
                            {tpl.fields?.subject || 'No subject'}
                          </div>
                        </button>
                        <div className="mt-2 pt-2 border-t border-slate-100 dark:border-slate-800 flex justify-end">
                          <button
                            type="button"
                            onClick={() => handleDeleteSaved(tpl)}
                            className="inline-flex items-center gap-1 text-xs text-rose-600 hover:text-rose-700 font-medium"
                          >
                            <RiDeleteBinLine size={13} /> Delete
                          </button>
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>
            )}

            {visibleStarters.length > 0 && (
              <div>
                <h2 className="text-xs font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400 mb-2">
                  Starter Templates ({visibleStarters.length})
                </h2>
                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
                  {visibleStarters.map((tpl) => {
                    const isSelected = !editingSavedId && selectedBaseKey === tpl.key;
                    return (
                      <button
                        key={tpl.key}
                        type="button"
                        onClick={() => selectTemplate(tpl, { isSaved: false })}
                        className={`text-left rounded-xl border p-3 transition bg-white dark:bg-slate-900 ${
                          isSelected
                            ? 'border-emerald-500 ring-2 ring-emerald-500/20'
                            : 'border-slate-200 dark:border-slate-800 hover:border-slate-300 dark:hover:border-slate-700'
                        }`}
                      >
                        <div className="flex items-center justify-between gap-2 mb-1.5">
                          <span className="text-[11px] font-semibold px-2 py-0.5 rounded-full bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-300">
                            {tpl.category}
                          </span>
                          <div className="flex items-center gap-1">
                            <span
                              className="w-3 h-3 rounded-full border border-black/10"
                              style={{ backgroundColor: tpl.defaults?.primary_color || '#062056' }}
                            />
                            <span
                              className="w-3 h-3 rounded-full border border-black/10"
                              style={{ backgroundColor: tpl.defaults?.accent_color || '#10B981' }}
                            />
                          </div>
                        </div>
                        <div className="text-sm font-semibold text-slate-900 dark:text-white truncate">
                          {tpl.title}
                        </div>
                        <div className="text-xs text-slate-500 dark:text-slate-400 truncate mt-0.5">
                          {tpl.defaults?.subject || ''}
                        </div>
                      </button>
                    );
                  })}
                </div>
              </div>
            )}

            {visibleStarters.length === 0 && visibleSaved.length === 0 && (
              <div className="rounded-xl border border-dashed border-slate-300 dark:border-slate-700 p-8 text-center text-sm text-slate-500">
                {activeCategory === 'My Saved'
                  ? 'No saved branded templates yet. Pick a starter template, customize your logo & colors, and click "Save My Template".'
                  : 'No templates match your search.'}
              </div>
            )}
          </div>
        )}

        {/* Editor + Live Preview Split */}
        <div className="grid grid-cols-1 xl:grid-cols-12 gap-6 items-start">
          {/* Left: Editor */}
          <div className="xl:col-span-5 rounded-2xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 p-4 sm:p-5 space-y-4">
            <div className="flex items-center justify-between gap-2 pb-3 border-b border-slate-100 dark:border-slate-800">
              <div className="min-w-0">
                <h3 className="text-base font-bold text-slate-900 dark:text-white truncate">
                  {selectedTitle || 'Template Editor'}
                </h3>
                <p className="text-xs text-slate-500 dark:text-slate-400">
                  {editingSavedId ? 'Editing saved template' : 'Editing starter copy (changes are safe)'}
                </p>
              </div>
              {selectedBaseKey && (
                <button
                  type="button"
                  onClick={() => {
                    const base = library.starters.find((s) => s.key === selectedBaseKey);
                    if (base) selectTemplate(base, { isSaved: false });
                  }}
                  title="Reset to starter defaults"
                  className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg text-xs font-medium text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800"
                >
                  <RiRefreshLine size={14} /> Reset
                </button>
              )}
            </div>

            {/* Brand settings */}
            <div className="space-y-3">
              <div className="text-xs font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400">
                Brand &amp; Theme
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <label className="block">
                  <span className="text-xs font-medium text-slate-700 dark:text-slate-300">Brand Name</span>
                  <input
                    type="text"
                    value={fields.brand_name}
                    onChange={(e) => updateField('brand_name', e.target.value)}
                    className="mt-1 w-full px-3 py-2 rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 text-sm text-slate-900 dark:text-white"
                  />
                </label>
                <label className="block">
                  <span className="text-xs font-medium text-slate-700 dark:text-slate-300">Website URL</span>
                  <input
                    type="url"
                    placeholder="https://yourcompany.com"
                    value={fields.website_url}
                    onChange={(e) => updateField('website_url', e.target.value)}
                    className="mt-1 w-full px-3 py-2 rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 text-sm text-slate-900 dark:text-white"
                  />
                </label>
              </div>
              <label className="block">
                <span className="text-xs font-medium text-slate-700 dark:text-slate-300">
                  Logo URL (optional https:// image)
                </span>
                <input
                  type="url"
                  placeholder="https://yourcompany.com/logo.png"
                  value={fields.logo_url}
                  onChange={(e) => updateField('logo_url', e.target.value)}
                  className="mt-1 w-full px-3 py-2 rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 text-sm text-slate-900 dark:text-white"
                />
              </label>
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5">
                {[
                  ['primary_color', 'Primary'],
                  ['accent_color', 'Accent'],
                  ['bg_color', 'Background'],
                  ['text_color', 'Text'],
                ].map(([key, label]) => (
                  <label key={key} className="block">
                    <span className="text-[11px] font-medium text-slate-600 dark:text-slate-400">{label}</span>
                    <div className="mt-1 flex items-center gap-1.5 rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 px-1.5 py-1">
                      <input
                        type="color"
                        value={/^#[0-9a-fA-F]{6}$/.test(fields[key] || '') ? fields[key] : '#062056'}
                        onChange={(e) => updateField(key, e.target.value)}
                        className="w-6 h-6 rounded border-0 bg-transparent cursor-pointer p-0 shrink-0"
                      />
                      <input
                        type="text"
                        value={fields[key]}
                        onChange={(e) => updateField(key, e.target.value)}
                        className="w-full min-w-0 text-[11px] font-mono bg-transparent text-slate-800 dark:text-slate-200 focus:outline-none"
                      />
                    </div>
                  </label>
                ))}
              </div>
            </div>

            {/* Content fields */}
            <div className="space-y-3 pt-2 border-t border-slate-100 dark:border-slate-800">
              <div className="text-xs font-bold uppercase tracking-wider text-slate-500 dark:text-slate-400">
                Message Content
              </div>
              <label className="block">
                <span className="text-xs font-medium text-slate-700 dark:text-slate-300">Email Subject</span>
                <input
                  type="text"
                  value={fields.subject}
                  onChange={(e) => updateField('subject', e.target.value)}
                  className="mt-1 w-full px-3 py-2 rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 text-sm text-slate-900 dark:text-white"
                />
              </label>
              <label className="block">
                <span className="text-xs font-medium text-slate-700 dark:text-slate-300">Heading</span>
                <input
                  type="text"
                  value={fields.heading}
                  onChange={(e) => updateField('heading', e.target.value)}
                  className="mt-1 w-full px-3 py-2 rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 text-sm text-slate-900 dark:text-white"
                />
              </label>
              <div>
                <div className="flex items-center justify-between gap-2 mb-1">
                  <span className="text-xs font-medium text-slate-700 dark:text-slate-300">Body</span>
                  <span className="text-[11px] text-slate-400">Click chip to insert</span>
                </div>
                <div className="flex flex-wrap gap-1.5 mb-2">
                  {MERGE_TAGS.map((tag) => (
                    <button
                      key={tag}
                      type="button"
                      onClick={() => insertMergeTag(tag)}
                      className="px-2 py-0.5 rounded-md bg-slate-100 dark:bg-slate-800 hover:bg-emerald-100 dark:hover:bg-emerald-900/40 text-[11px] font-mono text-slate-700 dark:text-slate-300 transition"
                    >
                      {tag}
                    </button>
                  ))}
                </div>
                <textarea
                  ref={bodyRef}
                  rows={6}
                  value={fields.body}
                  onChange={(e) => updateField('body', e.target.value)}
                  className="w-full px-3 py-2 rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 text-sm text-slate-900 dark:text-white leading-relaxed"
                />
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <label className="block">
                  <span className="text-xs font-medium text-slate-700 dark:text-slate-300">Button Label (optional)</span>
                  <input
                    type="text"
                    placeholder="e.g. Share Documents"
                    value={fields.cta_label}
                    onChange={(e) => updateField('cta_label', e.target.value)}
                    className="mt-1 w-full px-3 py-2 rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 text-sm text-slate-900 dark:text-white"
                  />
                </label>
                <label className="block">
                  <span className="text-xs font-medium text-slate-700 dark:text-slate-300">Button URL</span>
                  <input
                    type="url"
                    placeholder="https://..."
                    value={fields.cta_url}
                    onChange={(e) => updateField('cta_url', e.target.value)}
                    className="mt-1 w-full px-3 py-2 rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 text-sm text-slate-900 dark:text-white"
                  />
                </label>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <label className="block">
                  <span className="text-xs font-medium text-slate-700 dark:text-slate-300">Signature</span>
                  <input
                    type="text"
                    value={fields.signature_name}
                    onChange={(e) => updateField('signature_name', e.target.value)}
                    className="mt-1 w-full px-3 py-2 rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 text-sm text-slate-900 dark:text-white"
                  />
                </label>
                <label className="block">
                  <span className="text-xs font-medium text-slate-700 dark:text-slate-300">Footer Note</span>
                  <input
                    type="text"
                    value={fields.footer_text}
                    onChange={(e) => updateField('footer_text', e.target.value)}
                    className="mt-1 w-full px-3 py-2 rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 text-sm text-slate-900 dark:text-white"
                  />
                </label>
              </div>
            </div>
          </div>

          {/* Right: Live Responsive Preview */}
          <div className="xl:col-span-7 rounded-2xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 overflow-hidden xl:sticky xl:top-6">
            <div className="p-3 sm:p-4 border-b border-slate-200 dark:border-slate-800 flex flex-wrap items-center justify-between gap-2 bg-slate-50 dark:bg-slate-900/80">
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  onClick={() => setPreviewMode('desktop')}
                  className={`inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg text-xs font-semibold ${
                    previewMode === 'desktop'
                      ? 'bg-slate-900 text-white dark:bg-slate-100 dark:text-slate-900'
                      : 'text-slate-600 dark:text-slate-400 hover:bg-slate-200/70 dark:hover:bg-slate-800'
                  }`}
                >
                  <RiComputerLine size={14} /> Desktop
                </button>
                <button
                  type="button"
                  onClick={() => setPreviewMode('mobile')}
                  className={`inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg text-xs font-semibold ${
                    previewMode === 'mobile'
                      ? 'bg-slate-900 text-white dark:bg-slate-100 dark:text-slate-900'
                      : 'text-slate-600 dark:text-slate-400 hover:bg-slate-200/70 dark:hover:bg-slate-800'
                  }`}
                >
                  <RiSmartphoneLine size={14} /> Mobile
                </button>
                <button
                  type="button"
                  onClick={() => setSampleMode((v) => !v)}
                  className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg text-xs font-semibold border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 text-slate-700 dark:text-slate-300"
                >
                  {sampleMode ? <RiEyeLine size={14} /> : <RiCodeLine size={14} />}
                  {sampleMode ? 'Sample Data' : 'Merge Tags'}
                </button>
              </div>
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  onClick={() => handleCopy('html')}
                  className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg text-xs font-medium border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 text-slate-700 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800"
                >
                  {copiedType === 'html' ? <RiCheckLine size={14} className="text-emerald-600" /> : <RiFileCopyLine size={14} />}
                  {copiedType === 'html' ? 'Copied HTML' : 'Copy HTML'}
                </button>
                <button
                  type="button"
                  onClick={() => handleCopy('plain')}
                  className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg text-xs font-medium border border-slate-200 dark:border-slate-700 bg-white dark:bg-slate-950 text-slate-700 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800"
                >
                  {copiedType === 'plain' ? <RiCheckLine size={14} className="text-emerald-600" /> : <RiFileCopyLine size={14} />}
                  {copiedType === 'plain' ? 'Copied Text' : 'Copy Text'}
                </button>
              </div>
            </div>

            <div className="px-4 py-2.5 border-b border-slate-100 dark:border-slate-800 text-xs flex items-center justify-between gap-2 bg-white dark:bg-slate-950">
              <div className="truncate text-slate-700 dark:text-slate-300">
                <span className="font-semibold text-slate-400 mr-1.5">Subject:</span>
                {preview.subject || '—'}
              </div>
              {rendering && <span className="text-[11px] text-slate-400 shrink-0">Updating…</span>}
            </div>

            <div className="p-4 bg-slate-100 dark:bg-slate-950/60 flex justify-center">
              <iframe
                title="Live email template preview"
                srcDoc={preview.html || '<p style="font-family:sans-serif;padding:24px;color:#64748b;">Select a template to preview.</p>'}
                sandbox=""
                className={`bg-white rounded-xl border border-slate-200 dark:border-slate-800 shadow-sm transition-all duration-200 ${
                  previewMode === 'mobile' ? 'w-[375px] max-w-full' : 'w-full'
                } h-[560px]`}
              />
            </div>
          </div>
        </div>
      </div>

      {/* Save Modal */}
      {showSaveModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-950/60 backdrop-blur-sm">
          <form
            onSubmit={handleSaveTemplate}
            className="w-full max-w-md rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 p-5 space-y-4 shadow-2xl"
          >
            <div className="flex items-center justify-between">
              <h3 className="text-base font-bold text-slate-900 dark:text-white">
                {editingSavedId ? 'Update Saved Template' : 'Save Branded Template'}
              </h3>
              <button type="button" onClick={() => setShowSaveModal(false)} className="text-slate-400 hover:text-slate-600">
                <RiCloseLine size={20} />
              </button>
            </div>
            <label className="block">
              <span className="text-xs font-medium text-slate-700 dark:text-slate-300">Template Name</span>
              <input
                type="text"
                required
                value={saveTitle}
                onChange={(e) => setSaveTitle(e.target.value)}
                placeholder="e.g. Acme Diwali 2027"
                className="mt-1 w-full px-3 py-2 rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 text-sm text-slate-900 dark:text-white"
              />
            </label>
            <label className="block">
              <span className="text-xs font-medium text-slate-700 dark:text-slate-300">Category</span>
              <input
                type="text"
                value={editingSavedCategory}
                onChange={(e) => setEditingSavedCategory(e.target.value)}
                className="mt-1 w-full px-3 py-2 rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 text-sm text-slate-900 dark:text-white"
              />
            </label>
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setShowSaveModal(false)}
                className="px-3.5 py-2 rounded-lg border border-slate-200 dark:border-slate-700 text-sm text-slate-700 dark:text-slate-300"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={busy}
                className="px-4 py-2 rounded-lg bg-emerald-600 text-white text-sm font-semibold hover:bg-emerald-700 disabled:opacity-50"
              >
                {busy ? 'Saving…' : 'Save Template'}
              </button>
            </div>
          </form>
        </div>
      )}

      {/* Use in Campaign Modal */}
      {showCampaignModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-950/60 backdrop-blur-sm">
          <form
            onSubmit={handleApplyToCampaign}
            className="w-full max-w-md rounded-2xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 p-5 space-y-4 shadow-2xl"
          >
            <div className="flex items-center justify-between">
              <h3 className="text-base font-bold text-slate-900 dark:text-white">Insert Into Campaign</h3>
              <button type="button" onClick={() => setShowCampaignModal(false)} className="text-slate-400 hover:text-slate-600">
                <RiCloseLine size={20} />
              </button>
            </div>
            <p className="text-xs text-slate-600 dark:text-slate-400">
              Adds this template as the next HTML sequence step with <code className="font-mono">{'{{merge_tags}}'}</code> preserved. If the campaign is already approved/active, it will pause until you re-approve it.
            </p>
            <label className="block">
              <span className="text-xs font-medium text-slate-700 dark:text-slate-300">Target Campaign</span>
              <select
                value={targetCampaignId}
                onChange={(e) => setTargetCampaignId(e.target.value)}
                required
                className="mt-1 w-full px-3 py-2 rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 text-sm text-slate-900 dark:text-white"
              >
                <option value="">Select campaign…</option>
                {campaigns.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name} ({c.status || 'draft'})
                  </option>
                ))}
              </select>
            </label>
            <label className="block">
              <span className="text-xs font-medium text-slate-700 dark:text-slate-300">
                Wait days after previous step
              </span>
              <input
                type="number"
                min={0}
                max={365}
                value={waitDays}
                onChange={(e) => setWaitDays(e.target.value)}
                className="mt-1 w-full px-3 py-2 rounded-lg border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-950 text-sm text-slate-900 dark:text-white"
              />
            </label>
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setShowCampaignModal(false)}
                className="px-3.5 py-2 rounded-lg border border-slate-200 dark:border-slate-700 text-sm text-slate-700 dark:text-slate-300"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={busy || !targetCampaignId}
                className="px-4 py-2 rounded-lg bg-emerald-600 text-white text-sm font-semibold hover:bg-emerald-700 disabled:opacity-50"
              >
                {busy ? 'Inserting…' : 'Add Step to Campaign'}
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}
