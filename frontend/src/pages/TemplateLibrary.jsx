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
  RiSparkling2Line,
  RiImageLine,
  RiLinksLine,
  RiShieldCheckLine,
} from 'react-icons/ri';
import { api } from '../api';

const MERGE_TAGS = [
  '{{name}}',
  '{{company}}',
  '{{amount}}',
  '{{invoice_no}}',
  '{{due_date}}',
  '{{renewal_date}}',
  '{{unsubscribe_link}}',
];

const EMPTY_FIELDS = {
  brand_name: 'Your Brand',
  logo_url: '',
  hero_image_url: '',
  website_url: '',
  linkedin_url: '',
  instagram_url: '',
  twitter_url: '',
  primary_color: '#062056',
  accent_color: '#10B981',
  bg_color: '#F1F5F9',
  text_color: '#1E293B',
  content_padding: 28,
  animation_style: '',
  show_unsubscribe: true,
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
  const [activeCategory, setActiveCategory] = useState('Animated');
  const [searchQuery, setSearchQuery] = useState('');
  const [selectedTitle, setSelectedTitle] = useState('');
  const [selectedBaseKey, setSelectedBaseKey] = useState(null);
  const [editingSavedId, setEditingSavedId] = useState(null);
  const [editingSavedCategory, setEditingSavedCategory] = useState('Custom');
  const [fields, setFields] = useState(EMPTY_FIELDS);
  const [inspectorTab, setInspectorTab] = useState('brand'); // brand | content | links

  const [preview, setPreview] = useState({ subject: '', html: '', plain_text: '' });
  const [previewMode, setPreviewMode] = useState('desktop');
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
      animation_style: isSaved ? tpl.fields?.animation_style || '' : tpl.animation_style || '',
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
      setError(err?.message || 'Could not load template studio');
    } finally {
      setLoading(false);
    }
  }, [selectTemplate]);

  useEffect(() => {
    loadLibrary(false);
  }, [loadLibrary]);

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
    }, 150);
    return () => {
      if (renderTimerRef.current) clearTimeout(renderTimerRef.current);
    };
  }, [fields, sampleMode]);

  const categories = useMemo(() => {
    const ordered = ['Animated', 'Payments', 'Festivals', 'Milestones', 'Renewals'];
    const extra = (library.categories || []).filter((c) => !ordered.includes(c));
    return ['All', ...ordered.filter((c) => (library.categories || []).includes(c)), ...extra, 'My Saved'];
  }, [library.categories]);

  const visibleStarters = useMemo(() => {
    if (activeCategory === 'My Saved') return [];
    const q = searchQuery.trim().toLowerCase();
    return library.starters.filter((t) => {
      const catMatch = activeCategory === 'All' || t.category === activeCategory;
      const qMatch = !q || t.title.toLowerCase().includes(q) || t.category.toLowerCase().includes(q);
      return catMatch && qMatch;
    });
  }, [library.starters, activeCategory, searchQuery]);

  const visibleSaved = useMemo(() => {
    if (activeCategory !== 'All' && activeCategory !== 'My Saved') return [];
    const q = searchQuery.trim().toLowerCase();
    return library.saved.filter((t) => !q || t.title.toLowerCase().includes(q));
  }, [library.saved, activeCategory, searchQuery]);

  const updateField = (key, value) => setFields((prev) => ({ ...prev, [key]: value }));

  const insertMergeTag = (tag) => {
    setInspectorTab('content');
    requestAnimationFrame(() => {
      const el = bodyRef.current;
      if (!el) {
        updateField('body', `${fields.body}${fields.body ? ' ' : ''}${tag}`);
        return;
      }
      const start = el.selectionStart ?? fields.body.length;
      const end = el.selectionEnd ?? fields.body.length;
      updateField('body', fields.body.slice(0, start) + tag + fields.body.slice(end));
    });
  };

  const handleSaveTemplate = async (e) => {
    e?.preventDefault();
    const title = saveTitle.trim();
    if (!title) return setError('Enter a name for your template.');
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
        setNotice(`Saved "${saved.title}" to My Saved.`);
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

  const handleDeleteSaved = async (tpl) => {
    if (!window.confirm(`Delete "${tpl.title}"?`)) return;
    setBusy(true);
    try {
      await api.delete(`/crm/template-library/saved/${tpl.id}`);
      if (editingSavedId === tpl.id && library.starters[0]) selectTemplate(library.starters[0]);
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
      setError('Clipboard copy failed.');
    }
  };

  const openCampaignModal = async () => {
    setError('');
    setShowCampaignModal(true);
    try {
      const camps = await api.get('/campaigns');
      const list = Array.isArray(camps) ? camps : camps?.items || [];
      setCampaigns(list);
      if (list.length > 0 && !targetCampaignId) setTargetCampaignId(String(list[0].id));
    } catch (err) {
      setError(err?.message || 'Could not load campaigns');
    }
  };

  const handleApplyToCampaign = async (e) => {
    e.preventDefault();
    if (!targetCampaignId) return;
    setBusy(true);
    setError('');
    try {
      const res = await api.post('/crm/template-library/apply-to-campaign', {
        campaign_id: Number(targetCampaignId),
        fields,
        wait_days_after_previous: Number(waitDays) || 0,
      });
      setShowCampaignModal(false);
      setNotice(
        res.reapproval_required
          ? `Added as Step ${res.position + 1}. Campaign paused until you re-approve it.`
          : `Added as Step ${res.position + 1} with merge tags & opt-out footer.`
      );
    } catch (err) {
      setError(err?.message || 'Could not insert template into campaign');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="min-h-0 flex-1 flex flex-col overflow-hidden bg-[#F4F6FB]">
      {/* Studio Top Bar (Image 2 style) */}
      <div className="shrink-0 bg-white border-b border-slate-200 px-4 sm:px-6 py-3 flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5 min-w-0">
          <span className="w-9 h-9 rounded-xl bg-[#062056] text-[#84F500] flex items-center justify-center shrink-0">
            <RiPaletteLine size={18} />
          </span>
          <div className="min-w-0">
            <h1 className="text-base font-extrabold text-[#062056] truncate">
              {selectedTitle || 'Branded Template Studio'}
            </h1>
            <p className="text-[11px] text-slate-500 truncate">
              5 Animated Branded Templates · Payments · Country Festivals · Visible Unsubscribe Guard
            </p>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => {
              setEditingSavedId(null);
              setSaveTitle(selectedTitle ? `${selectedTitle} (Copy)` : 'My Template');
              setShowSaveModal(true);
            }}
            className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl border border-slate-200 bg-white text-xs font-semibold text-slate-700 hover:bg-slate-50"
          >
            <RiAddLine size={15} /> Copy
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => (editingSavedId ? handleSaveTemplate() : setShowSaveModal(true))}
            className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-xl border border-slate-200 bg-slate-900 text-white text-xs font-bold hover:opacity-90"
          >
            <RiSaveLine size={14} /> {editingSavedId ? 'Update' : 'Save Draft'}
          </button>
          <button
            type="button"
            onClick={openCampaignModal}
            className="inline-flex items-center gap-1.5 px-4 py-1.5 rounded-xl bg-emerald-600 text-white text-xs font-bold hover:bg-emerald-700 shadow-sm"
          >
            <RiSendPlaneLine size={14} /> Use in Campaign
          </button>
        </div>
      </div>

      {(error || notice) && (
        <div className="shrink-0 px-4 pt-2.5 space-y-2">
          {error && (
            <div className="flex items-center gap-2 px-3.5 py-2 rounded-xl bg-rose-50 border border-rose-200 text-rose-800 text-xs">
              <RiAlertLine size={15} /> <span className="flex-1">{error}</span>
              <button type="button" onClick={() => setError('')}><RiCloseLine size={15} /></button>
            </div>
          )}
          {notice && (
            <div className="flex items-center gap-2 px-3.5 py-2 rounded-xl bg-emerald-50 border border-emerald-200 text-emerald-800 text-xs">
              <RiCheckLine size={15} /> <span className="flex-1">{notice}</span>
              <button type="button" onClick={() => setNotice('')}><RiCloseLine size={15} /></button>
            </div>
          )}
        </div>
      )}

      {/* 3-Pane Studio Body (Image 2 Layout) */}
      <div className="flex-1 min-h-0 grid grid-cols-1 lg:grid-cols-12 overflow-y-auto lg:overflow-hidden">
        {/* LEFT PANE: Templates & Blocks */}
        <aside className="lg:col-span-3 border-b lg:border-b-0 lg:border-r border-slate-200 bg-white lg:overflow-y-auto p-3.5 space-y-3">
          <input
            type="text"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            placeholder="Search templates..."
            className="w-full px-3 py-2 rounded-xl border border-slate-200 bg-[#F8FAFC] text-xs focus:outline-none focus:ring-2 focus:ring-emerald-500"
          />

          <div className="flex flex-wrap gap-1.5">
            {categories.map((cat) => (
              <button
                key={cat}
                type="button"
                onClick={() => setActiveCategory(cat)}
                className={`px-2.5 py-1 rounded-full text-[11px] font-semibold border transition ${
                  activeCategory === cat
                    ? 'bg-[#062056] text-white border-[#062056]'
                    : 'bg-white text-slate-600 border-slate-200 hover:border-slate-300'
                }`}
              >
                {cat === 'Animated' ? '✨ Animated' : cat}
              </button>
            ))}
          </div>

          <div className="space-y-2 pb-4">
            {loading && <div className="text-xs text-slate-400 py-4">Loading…</div>}
            {visibleSaved.map((tpl) => (
              <div
                key={`saved-${tpl.id}`}
                className={`rounded-xl border p-2.5 transition ${
                  editingSavedId === tpl.id ? 'border-emerald-500 bg-emerald-50/40' : 'border-slate-200 hover:border-slate-300'
                }`}
              >
                <button type="button" onClick={() => selectTemplate(tpl, { isSaved: true })} className="w-full text-left">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-[10px] font-bold uppercase text-indigo-700 flex items-center gap-1">
                      <RiBookmarkLine size={11} /> Saved
                    </span>
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        handleDeleteSaved(tpl);
                      }}
                      className="text-rose-500 hover:text-rose-700"
                      aria-label="Delete saved template"
                    >
                      <RiDeleteBinLine size={12} />
                    </button>
                  </div>
                  <div className="text-xs font-bold text-slate-900 mt-1 truncate">{tpl.title}</div>
                </button>
              </div>
            ))}
            {visibleStarters.map((tpl) => {
              const selected = !editingSavedId && selectedBaseKey === tpl.key;
              return (
                <button
                  key={tpl.key}
                  type="button"
                  onClick={() => selectTemplate(tpl, { isSaved: false })}
                  className={`w-full text-left rounded-xl border p-2.5 transition ${
                    selected ? 'border-emerald-500 bg-emerald-50/40 ring-1 ring-emerald-500/20' : 'border-slate-200 bg-white hover:border-slate-300'
                  }`}
                >
                  <div className="flex items-center justify-between gap-1">
                    <span className="text-[10px] font-bold px-2 py-0.5 rounded-full bg-slate-100 text-slate-700 inline-flex items-center gap-1">
                      {tpl.animated && <RiSparkling2Line size={10} className="text-amber-500" />}
                      {tpl.category}
                    </span>
                    <div className="flex gap-1">
                      <span className="w-2.5 h-2.5 rounded-full border border-black/10" style={{ backgroundColor: tpl.defaults?.primary_color || '#062056' }} />
                      <span className="w-2.5 h-2.5 rounded-full border border-black/10" style={{ backgroundColor: tpl.defaults?.accent_color || '#10B981' }} />
                    </div>
                  </div>
                  <div className="text-xs font-bold text-[#062056] mt-1.5 truncate">{tpl.title}</div>
                  <div className="text-[11px] text-slate-500 truncate mt-0.5">{tpl.defaults?.subject || ''}</div>
                </button>
              );
            })}
          </div>
        </aside>

        {/* CENTER PANE: Clean Live Canvas Preview */}
        <main className="lg:col-span-6 bg-[#EEF1F7] flex flex-col min-h-[520px] lg:overflow-hidden">
          <div className="shrink-0 bg-white/90 border-b border-slate-200 px-3 py-2 flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                onClick={() => setPreviewMode('desktop')}
                className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-xs font-semibold ${
                  previewMode === 'desktop' ? 'bg-[#062056] text-white' : 'text-slate-600 hover:bg-slate-100'
                }`}
              >
                <RiComputerLine size={13} /> Desktop
              </button>
              <button
                type="button"
                onClick={() => setPreviewMode('mobile')}
                className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-xs font-semibold ${
                  previewMode === 'mobile' ? 'bg-[#062056] text-white' : 'text-slate-600 hover:bg-slate-100'
                }`}
              >
                <RiSmartphoneLine size={13} /> Mobile
              </button>
              <button
                type="button"
                onClick={() => setSampleMode((v) => !v)}
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-xs font-semibold border border-slate-200 bg-white text-slate-700"
              >
                {sampleMode ? <RiEyeLine size={13} /> : <RiCodeLine size={13} />}
                {sampleMode ? 'Sample' : 'Tags'}
              </button>
            </div>
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                onClick={() => handleCopy('html')}
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-[11px] font-semibold border border-slate-200 bg-white text-slate-700 hover:bg-slate-50"
              >
                {copiedType === 'html' ? <RiCheckLine size={13} className="text-emerald-600" /> : <RiFileCopyLine size={13} />}
                {copiedType === 'html' ? 'Copied' : 'HTML'}
              </button>
              <button
                type="button"
                onClick={() => handleCopy('plain')}
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-[11px] font-semibold border border-slate-200 bg-white text-slate-700 hover:bg-slate-50"
              >
                {copiedType === 'plain' ? <RiCheckLine size={13} className="text-emerald-600" /> : <RiFileCopyLine size={13} />}
                Text
              </button>
            </div>
          </div>

          <div className="shrink-0 px-4 py-1.5 bg-white border-b border-slate-200 text-xs flex items-center justify-between gap-2">
            <span className="truncate text-slate-700">
              <strong className="text-slate-400 mr-1">Subject:</strong>
              {preview.subject || '—'}
            </span>
            {rendering && <span className="text-[11px] text-slate-400">Updating…</span>}
          </div>

          <div className="flex-1 min-h-0 p-4 flex justify-center overflow-y-auto pb-20 lg:pb-6">
            <iframe
              title="Live template preview"
              srcDoc={preview.html || '<p style="font-family:sans-serif;padding:24px;color:#64748b;">Select a template.</p>'}
              sandbox=""
              className={`bg-white rounded-2xl border border-slate-200 shadow-md transition-all duration-200 ${
                previewMode === 'mobile' ? 'w-[375px] max-w-full' : 'w-full max-w-[660px]'
              } h-[600px]`}
            />
          </div>
        </main>

        {/* RIGHT PANE: Properties Inspector (Image 2 style) */}
        <aside className="lg:col-span-3 border-t lg:border-t-0 lg:border-l border-slate-200 bg-white lg:overflow-y-auto p-4 pb-24 lg:pb-8 space-y-4">
          <div className="grid grid-cols-3 gap-1 p-1 rounded-xl bg-slate-100 text-[11px] font-bold">
            {[
              ['brand', 'Brand'],
              ['content', 'Copy'],
              ['links', 'Links'],
            ].map(([k, lbl]) => (
              <button
                key={k}
                type="button"
                onClick={() => setInspectorTab(k)}
                className={`py-1.5 rounded-lg transition ${
                  inspectorTab === k ? 'bg-white text-[#062056] shadow-sm' : 'text-slate-500'
                }`}
              >
                {lbl}
              </button>
            ))}
          </div>

          {inspectorTab === 'brand' && (
            <div className="space-y-3">
              <label className="block">
                <span className="text-[11px] font-bold text-slate-600">Brand Name</span>
                <input
                  type="text"
                  value={fields.brand_name}
                  onChange={(e) => updateField('brand_name', e.target.value)}
                  className="mt-1 w-full px-3 py-2 rounded-xl border border-slate-200 bg-[#F8FAFC] text-xs"
                />
              </label>
              <label className="block">
                <span className="text-[11px] font-bold text-slate-600 flex items-center gap-1"><RiImageLine size={13} /> Logo URL (https://)</span>
                <input
                  type="url"
                  placeholder="https://yourbrand.com/logo.png"
                  value={fields.logo_url}
                  onChange={(e) => updateField('logo_url', e.target.value)}
                  className="mt-1 w-full px-3 py-2 rounded-xl border border-slate-200 bg-[#F8FAFC] text-xs"
                />
              </label>
              <label className="block">
                <span className="text-[11px] font-bold text-slate-600 flex items-center gap-1"><RiImageLine size={13} /> Hero Banner URL (optional)</span>
                <input
                  type="url"
                  placeholder="https://yourbrand.com/banner.jpg"
                  value={fields.hero_image_url}
                  onChange={(e) => updateField('hero_image_url', e.target.value)}
                  className="mt-1 w-full px-3 py-2 rounded-xl border border-slate-200 bg-[#F8FAFC] text-xs"
                />
              </label>
              <label className="block">
                <span className="text-[11px] font-bold text-slate-600">Animation Style</span>
                <select
                  value={fields.animation_style || ''}
                  onChange={(e) => updateField('animation_style', e.target.value)}
                  className="mt-1 w-full px-3 py-2 rounded-xl border border-slate-200 bg-[#F8FAFC] text-xs"
                >
                  <option value="">Static (Classic)</option>
                  <option value="shimmer_hero">Shimmer Gradient Header</option>
                  <option value="pulse_accent">Pulsing CTA Button</option>
                  <option value="festive_glow">Festive Glow Frame</option>
                  <option value="status_badge">Invoice Spotlight</option>
                </select>
              </label>
              <div className="grid grid-cols-2 gap-2">
                {[
                  ['primary_color', 'Primary'],
                  ['accent_color', 'Accent'],
                  ['bg_color', 'Canvas'],
                  ['text_color', 'Text'],
                ].map(([key, label]) => (
                  <label key={key} className="block">
                    <span className="text-[10px] font-bold text-slate-500">{label}</span>
                    <div className="mt-1 flex items-center gap-1.5 rounded-lg border border-slate-200 bg-[#F8FAFC] px-1.5 py-1">
                      <input
                        type="color"
                        value={/^#[0-9a-fA-F]{6}$/.test(fields[key] || '') ? fields[key] : '#062056'}
                        onChange={(e) => updateField(key, e.target.value)}
                        className="w-5 h-5 rounded border-0 bg-transparent cursor-pointer p-0"
                      />
                      <input
                        type="text"
                        value={fields[key]}
                        onChange={(e) => updateField(key, e.target.value)}
                        className="w-full min-w-0 text-[10px] font-mono bg-transparent focus:outline-none"
                      />
                    </div>
                  </label>
                ))}
              </div>
              <label className="block">
                <div className="flex justify-between text-[11px] font-bold text-slate-600">
                  <span>Content Padding</span>
                  <span>{fields.content_padding}px</span>
                </div>
                <input
                  type="range"
                  min={12}
                  max={48}
                  value={fields.content_padding}
                  onChange={(e) => updateField('content_padding', Number(e.target.value))}
                  className="w-full mt-1 accent-[#062056]"
                />
              </label>
            </div>
          )}

          {inspectorTab === 'content' && (
            <div className="space-y-3">
              <label className="block">
                <span className="text-[11px] font-bold text-slate-600">Subject</span>
                <input
                  type="text"
                  value={fields.subject}
                  onChange={(e) => updateField('subject', e.target.value)}
                  className="mt-1 w-full px-3 py-2 rounded-xl border border-slate-200 bg-[#F8FAFC] text-xs"
                />
              </label>
              <label className="block">
                <span className="text-[11px] font-bold text-slate-600">Heading</span>
                <input
                  type="text"
                  value={fields.heading}
                  onChange={(e) => updateField('heading', e.target.value)}
                  className="mt-1 w-full px-3 py-2 rounded-xl border border-slate-200 bg-[#F8FAFC] text-xs"
                />
              </label>
              <div>
                <span className="text-[11px] font-bold text-slate-600 block mb-1">Insert Variable</span>
                <div className="flex flex-wrap gap-1 mb-2">
                  {MERGE_TAGS.map((tag) => (
                    <button
                      key={tag}
                      type="button"
                      onClick={() => insertMergeTag(tag)}
                      className="px-2 py-0.5 rounded bg-slate-100 hover:bg-emerald-100 text-[10px] font-mono text-slate-700"
                    >
                      {tag}
                    </button>
                  ))}
                </div>
                <textarea
                  ref={bodyRef}
                  rows={7}
                  value={fields.body}
                  onChange={(e) => updateField('body', e.target.value)}
                  className="w-full px-3 py-2 rounded-xl border border-slate-200 bg-[#F8FAFC] text-xs leading-relaxed"
                />
              </div>
              <label className="block">
                <span className="text-[11px] font-bold text-slate-600">Signature</span>
                <input
                  type="text"
                  value={fields.signature_name}
                  onChange={(e) => updateField('signature_name', e.target.value)}
                  className="mt-1 w-full px-3 py-2 rounded-xl border border-slate-200 bg-[#F8FAFC] text-xs"
                />
              </label>
              <label className="block">
                <span className="text-[11px] font-bold text-slate-600">Footer Note</span>
                <input
                  type="text"
                  value={fields.footer_text}
                  onChange={(e) => updateField('footer_text', e.target.value)}
                  className="mt-1 w-full px-3 py-2 rounded-xl border border-slate-200 bg-[#F8FAFC] text-xs"
                />
              </label>
            </div>
          )}

          {inspectorTab === 'links' && (
            <div className="space-y-3">
              <div className="text-[11px] font-bold text-slate-500 flex items-center gap-1 uppercase"><RiLinksLine size={13} /> Button &amp; Social Links</div>
              {[
                ['cta_label', 'Button Label', 'e.g. Pay Invoice'],
                ['cta_url', 'Button URL', 'https://...'],
                ['website_url', 'Website URL', 'https://yourbrand.com'],
                ['linkedin_url', 'LinkedIn URL', 'https://linkedin.com/company/...'],
                ['instagram_url', 'Instagram URL', 'https://instagram.com/...'],
                ['twitter_url', 'X / Twitter URL', 'https://x.com/...'],
              ].map(([k, lbl, ph]) => (
                <label key={k} className="block">
                  <span className="text-[11px] font-bold text-slate-600">{lbl}</span>
                  <input
                    type={k === 'cta_label' ? 'text' : 'url'}
                    placeholder={ph}
                    value={fields[k] || ''}
                    onChange={(e) => updateField(k, e.target.value)}
                    className="mt-1 w-full px-3 py-2 rounded-xl border border-slate-200 bg-[#F8FAFC] text-xs"
                  />
                </label>
              ))}
            </div>
          )}

          {/* Always-visible Opt-Out Compliance Guard Toggle */}
          <div className="pt-3 border-t border-slate-100">
            <label className="flex items-start gap-2.5 p-3 rounded-xl bg-emerald-50 border border-emerald-200 cursor-pointer">
              <input
                type="checkbox"
                checked={fields.show_unsubscribe !== false}
                onChange={(e) => updateField('show_unsubscribe', e.target.checked)}
                className="mt-0.5 rounded border-emerald-400"
              />
              <div className="text-[11px] text-emerald-900 leading-snug">
                <div className="font-bold flex items-center gap-1">
                  <RiShieldCheckLine size={13} /> Include Unsubscribe Link
                </div>
                Adds a subtle visible opt-out footer. Even if toggled off, sellGym still auto-appends one when sending campaigns.
              </div>
            </label>
          </div>
        </aside>
      </div>

      {/* Save Modal */}
      {showSaveModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-950/50 backdrop-blur-sm">
          <form onSubmit={handleSaveTemplate} className="w-full max-w-md rounded-2xl bg-white border border-slate-200 p-5 space-y-4 shadow-2xl">
            <div className="flex items-center justify-between">
              <h3 className="text-base font-bold text-[#062056]">Save Branded Template</h3>
              <button type="button" onClick={() => setShowSaveModal(false)}><RiCloseLine size={20} /></button>
            </div>
            <label className="block">
              <span className="text-xs font-semibold text-slate-700">Template Name</span>
              <input
                type="text"
                required
                value={saveTitle}
                onChange={(e) => setSaveTitle(e.target.value)}
                className="mt-1 w-full px-3 py-2 rounded-xl border border-slate-200 bg-[#F8FAFC] text-sm"
              />
            </label>
            <div className="flex justify-end gap-2">
              <button type="button" onClick={() => setShowSaveModal(false)} className="px-3.5 py-2 rounded-xl border border-slate-200 text-sm">Cancel</button>
              <button type="submit" disabled={busy} className="px-4 py-2 rounded-xl bg-emerald-600 text-white text-sm font-bold">Save</button>
            </div>
          </form>
        </div>
      )}

      {/* Use in Campaign Modal */}
      {showCampaignModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-950/50 backdrop-blur-sm">
          <form onSubmit={handleApplyToCampaign} className="w-full max-w-md rounded-2xl bg-white border border-slate-200 p-5 space-y-4 shadow-2xl">
            <div className="flex items-center justify-between">
              <h3 className="text-base font-bold text-[#062056]">Insert Into Campaign</h3>
              <button type="button" onClick={() => setShowCampaignModal(false)}><RiCloseLine size={20} /></button>
            </div>
            <p className="text-xs text-slate-600">
              Adds this branded HTML template as the next sequence step with merge tags and opt-out footer preserved.
            </p>
            <label className="block">
              <span className="text-xs font-semibold text-slate-700">Target Campaign</span>
              <select
                value={targetCampaignId}
                onChange={(e) => setTargetCampaignId(e.target.value)}
                required
                className="mt-1 w-full px-3 py-2 rounded-xl border border-slate-200 bg-[#F8FAFC] text-sm"
              >
                <option value="">Select campaign…</option>
                {campaigns.map((c) => (
                  <option key={c.id} value={c.id}>{c.name} ({c.status || 'draft'})</option>
                ))}
              </select>
            </label>
            <label className="block">
              <span className="text-xs font-semibold text-slate-700">Wait days after previous step</span>
              <input
                type="number"
                min={0}
                max={365}
                value={waitDays}
                onChange={(e) => setWaitDays(e.target.value)}
                className="mt-1 w-full px-3 py-2 rounded-xl border border-slate-200 bg-[#F8FAFC] text-sm"
              />
            </label>
            <div className="flex justify-end gap-2">
              <button type="button" onClick={() => setShowCampaignModal(false)} className="px-3.5 py-2 rounded-xl border border-slate-200 text-sm">Cancel</button>
              <button type="submit" disabled={busy || !targetCampaignId} className="px-4 py-2 rounded-xl bg-emerald-600 text-white text-sm font-bold">Add Step</button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}
