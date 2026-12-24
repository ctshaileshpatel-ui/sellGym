import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { useLocation } from 'react-router-dom';
import {
  RiAddLine,
  RiCheckLine,
  RiCloseLine,
  RiDeleteBinLine,
  RiEditLine,
  RiEyeLine,
  RiFileCopyLine,
  RiHeartFill,
  RiHeartLine,
  RiLayoutMasonryLine,
  RiPaletteLine,
  RiQuillPenLine,
  RiSearchLine,
  RiSparkling2Line,
  RiStarFill,
  RiStarLine,
  RiTimeLine,
  RiUploadCloud2Line,
} from 'react-icons/ri';
import { api } from '../api';
import { useNotify } from '../context/NotificationContext';
import { useConfirm } from '../context/ConfirmContext';
import { Button } from '../components/ui/Button';
import { Card } from '../components/ui/Card';
import StudioPreviewModal from '../components/studio/StudioPreviewModal';
import EmailVisualEditor from '../components/studio/EmailVisualEditor';

const EMPTY_SIG_FIELDS = {
  full_name: 'Alex Rivera',
  job_title: 'VP of Growth',
  company: 'SellGym',
  email: 'alex@sellgym.in',
  phone: '+1 (415) 555-0148',
  website: 'https://www.sellgym.in',
  location: 'San Francisco, CA',
  description: 'Helping B2B teams run consistent, high-converting cold outreach.',
  custom_text: '',
  cta_label: 'Book a 15-min Walkthrough',
  cta_url: 'https://www.sellgym.in',
  photo_url: '',
  logo_url: '',
};

const EMPTY_SIG_STYLE = {
  primary_color: '#062056',
  accent_color: '#84f500',
  text_color: '#334155',
  font_family: 'Arial, Helvetica, sans-serif',
  icon_style: 'rounded_brand',
  icon_alignment: 'left',
  custom_icon_color: '',
};

function wrapThumbDoc(html) {
  const origin = typeof window !== 'undefined' ? window.location.origin : '';
  return `<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8" />
${origin ? `<base href="${origin}/" />` : ''}
<style>
  html, body { margin: 0; padding: 10px; background: #f8fafc; overflow: hidden; pointer-events: none; width: 620px; box-sizing: border-box; }
  img { max-width: 100%; height: auto; }
  table { max-width: 100%; }
</style>
</head>
<body>${html || ''}</body>
</html>`;
}

function buildSigPreviewSrcDoc(html) {
  const origin = typeof window !== 'undefined' ? window.location.origin : '';
  return `<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8" />
${origin ? `<base href="${origin}/" />` : ''}
<style>
  html, body { margin: 0; padding: 14px; background: #ffffff; font-family: Arial, Helvetica, sans-serif; }
  img { max-width: 100%; }
</style>
</head>
<body>${html || ''}</body>
</html>`;
}

/**
 * Dynamically scales a 620px-wide email HTML card to fill 100% of its card width
 * across mobile, tablet, and desktop breakpoints without dead gutters or overflow.
 */
function ScaledEmailThumb({ html, title }) {
  const boxRef = useRef(null);
  const [scale, setScale] = useState(0.56);

  useEffect(() => {
    const el = boxRef.current;
    if (!el) return undefined;
    const update = () => {
      const w = el.clientWidth;
      if (w > 0) setScale(w / 620);
    };
    update();
    if (typeof ResizeObserver !== 'undefined') {
      const ro = new ResizeObserver(update);
      ro.observe(el);
      return () => ro.disconnect();
    }
    window.addEventListener('resize', update);
    return () => window.removeEventListener('resize', update);
  }, []);

  return (
    <div ref={boxRef} className="w-full h-full relative overflow-hidden bg-slate-100">
      <iframe
        title={title}
        sandbox="allow-same-origin"
        srcDoc={wrapThumbDoc(html)}
        style={{
          width: '620px',
          height: '640px',
          transform: `scale(${scale})`,
          transformOrigin: 'top left',
        }}
        className="border-0 pointer-events-none select-none block"
      />
    </div>
  );
}

export default function EmailStudio() {
  const location = useLocation();
  const notify = useNotify();
  const confirm = useConfirm();

  const initialTab = location.pathname.includes('/signatures') ? 'signatures' : 'templates';
  const [activeTab, setActiveTab] = useState(initialTab);

  useEffect(() => {
    if (location.pathname.includes('/signatures')) setActiveTab('signatures');
    else if (location.pathname.includes('/templates')) setActiveTab('templates');
  }, [location.pathname]);

  const [meta, setMeta] = useState({ categories: [], variables: [], social_platforms: [], signature_layouts: [] });
  const [templates, setTemplates] = useState([]);
  const [signatures, setSignatures] = useState([]);
  const [inboxAssignments, setInboxAssignments] = useState({});
  const [inboxes, setInboxes] = useState([]);
  const [loading, setLoading] = useState(true);

  // Template gallery filters
  const [category, setCategory] = useState('all');
  const [searchQ, setSearchQ] = useState('');
  const [favoritesOnly, setFavoritesOnly] = useState(false);
  const [recentOnly, setRecentOnly] = useState(false);

  // Template customize/create modal state
  const [editingTpl, setEditingTpl] = useState(null);
  const [tplForm, setTplForm] = useState({
    name: '',
    category: 'professional',
    description: '',
    subject_default: '',
    preview_text: '',
    design_json: {},
    body_html: '',
  });
  const [savingTpl, setSavingTpl] = useState(false);

  // Live Preview + Test Email modal state
  const [previewConfig, setPreviewConfig] = useState(null);

  // Signature builder state
  const [editingSigId, setEditingSigId] = useState(null);
  const [sigForm, setSigForm] = useState({
    name: 'Primary Executive Signature',
    layout_key: 'classic_corporate',
    is_default: false,
    fields_json: { ...EMPTY_SIG_FIELDS },
    socials_json: {
      linkedin: { enabled: true, url: 'https://linkedin.com/company/sellgym' },
      company_website: { enabled: true, url: 'https://www.sellgym.in' },
      custom_links: [],
    },
    style_json: { ...EMPTY_SIG_STYLE },
  });
  const [sigLiveHtml, setSigLiveHtml] = useState('');
  const [savingSig, setSavingSig] = useState(false);
  const [uploadingAsset, setUploadingAsset] = useState('');
  const photoInputRef = useRef(null);
  const logoInputRef = useRef(null);

  const loadStudio = useCallback(async () => {
    setLoading(true);
    try {
      const [metaRes, tplRes, sigRes, ibRes] = await Promise.all([
        api.get('/studio/meta'),
        api.get('/studio/templates'),
        api.get('/studio/signatures'),
        api.get('/inboxes').catch(() => []),
      ]);
      setMeta(metaRes || {});
      setTemplates(tplRes?.items || []);
      setSignatures(sigRes?.items || []);
      setInboxAssignments(sigRes?.inbox_assignments || {});
      const ibList = Array.isArray(ibRes) ? ibRes : (ibRes?.items || []);
      setInboxes(ibList);
    } catch (err) {
      notify(err?.message || 'Failed to load Email Design Studio', 'error');
    } finally {
      setLoading(false);
    }
  }, [notify]);

  useEffect(() => {
    loadStudio();
  }, [loadStudio]);

  // Escape closes template customizer cleanly
  useEffect(() => {
    if (!editingTpl) return undefined;
    const onKey = (e) => {
      if (e.key === 'Escape') setEditingTpl(null);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [editingTpl]);

  // Live server-rendered preview for active Signature Designer state
  useEffect(() => {
    if (activeTab !== 'signatures') return undefined;
    let mounted = true;
    const timer = setTimeout(async () => {
      try {
        const res = await api.post('/studio/preview', {
          subject: 'Signature Preview',
          body_html: '',
          is_html: true,
          signature_mode: 'specific',
          signature_data: {
            layout_key: sigForm.layout_key,
            fields_json: sigForm.fields_json,
            socials_json: sigForm.socials_json,
            style_json: sigForm.style_json,
          },
        });
        if (mounted) setSigLiveHtml(res?.signature_html || '');
      } catch {
        // Keep last good preview while typing partial URLs
      }
    }, 150);
    return () => {
      mounted = false;
      clearTimeout(timer);
    };
  }, [activeTab, sigForm]);

  const filteredTemplates = useMemo(() => {
    return templates.filter((t) => {
      if (category !== 'all' && t.category !== category) return false;
      if (favoritesOnly && !t.is_favorite) return false;
      if (recentOnly && !t.last_used_at) return false;
      if (searchQ.trim()) {
        const q = searchQ.trim().toLowerCase();
        const hay = `${t.name} ${t.description} ${t.subject_default} ${t.category}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [templates, category, favoritesOnly, recentOnly, searchQ]);

  const handleToggleFavorite = async (tpl) => {
    try {
      const res = await api.post(`/studio/templates/${tpl.id}/favorite`, { is_favorite: !tpl.is_favorite });
      setTemplates((prev) => prev.map((x) => (x.id === tpl.id ? { ...x, is_favorite: res.is_favorite } : x)));
    } catch (err) {
      notify(err?.message || 'Failed to update favorite', 'error');
    }
  };

  const handleDuplicateTemplate = async (tpl) => {
    try {
      const copy = await api.post(`/studio/templates/${tpl.id}/duplicate`, {});
      setTemplates((prev) => [copy, ...prev]);
      notify(`Duplicated "${tpl.name}" as an editable custom template`, 'success');
    } catch (err) {
      notify(err?.message || 'Failed to duplicate template', 'error');
    }
  };

  const handleDeleteTemplate = async (tpl) => {
    const ok = await confirm(`Delete custom template "${tpl.name}"? Existing campaigns keep their saved snapshot.`);
    if (!ok) return;
    try {
      await api.del(`/studio/templates/${tpl.id}`);
      setTemplates((prev) => prev.filter((x) => x.id !== tpl.id));
      notify('Custom template deleted', 'success');
    } catch (err) {
      notify(err?.message || 'Failed to delete template', 'error');
    }
  };

  const openTemplateCustomizer = (tpl) => {
    setEditingTpl(tpl || { isNew: true });
    if (tpl) {
      setTplForm({
        name: tpl.is_system ? `${tpl.name} (Custom)` : tpl.name,
        category: tpl.category || 'professional',
        description: tpl.description || '',
        subject_default: tpl.subject_default || '',
        preview_text: tpl.preview_text || '',
        design_json: JSON.parse(JSON.stringify(tpl.design_json || { layout_key: 'executive_minimal' })),
        body_html: tpl.design_json?.body_html || '',
      });
    } else {
      setTplForm({
        name: 'My Custom Template',
        category: 'minimal_editorial',
        description: 'Custom reusable layout',
        subject_default: '[Subject line]',
        preview_text: '[Preview text]',
        design_json: {
          layout_key: 'pure_minimal',
          primary_color: '#111827',
          accent_color: '#6b7280',
          bg_color: '#fafafa',
          card_bg: '#ffffff',
          text_color: '#1f2937',
          text_align: 'left',
          show_logo: true,
          logo_text: '[Logo]',
          logo_position: 'left',
          headline: '[Heading]',
          show_subheadline: true,
          subheadline: '[Subheading]',
          show_divider: true,
          divider_color: '#e5e7eb',
          show_cta: true,
          cta_label: '[Button label]',
          cta_url: 'https://example.com',
          footer_text: '[Footer note]',
          spacing: 'airy',
        },
        body_html: '<p>[Write your text]</p><p>[Write your text]</p>',
      });
    }
  };

  const handleSaveTemplate = async () => {
    if (!tplForm.name.trim()) {
      notify('Template name is required', 'error');
      return;
    }
    setSavingTpl(true);
    try {
      const mergedDesign = {
        ...(tplForm.design_json || {}),
        body_html: tplForm.body_html,
      };
      const payload = {
        name: tplForm.name.trim(),
        category: tplForm.category,
        description: tplForm.description,
        subject_default: tplForm.subject_default,
        preview_text: tplForm.preview_text,
        design_json: mergedDesign,
      };
      let saved;
      if (editingTpl && !editingTpl.isNew && !editingTpl.is_system) {
        saved = await api.patch(`/studio/templates/${editingTpl.id}`, payload);
        setTemplates((prev) => prev.map((t) => (t.id === saved.id ? saved : t)));
        notify('Custom template updated', 'success');
      } else {
        saved = await api.post('/studio/templates', payload);
        setTemplates((prev) => [saved, ...prev]);
        notify('Saved new custom template to your library', 'success');
      }
      setEditingTpl(null);
    } catch (err) {
      notify(err?.message || 'Failed to save template', 'error');
    } finally {
      setSavingTpl(false);
    }
  };

  const loadSignatureIntoEditor = (sig) => {
    setEditingSigId(sig.id);
    setSigForm({
      name: sig.name || 'Signature',
      layout_key: sig.layout_key || 'classic_corporate',
      is_default: Boolean(sig.is_default),
      fields_json: { ...EMPTY_SIG_FIELDS, ...(sig.fields_json || {}) },
      socials_json: { custom_links: [], ...(sig.socials_json || {}) },
      style_json: { ...EMPTY_SIG_STYLE, ...(sig.style_json || {}) },
    });
  };

  const resetSignatureForm = () => {
    setEditingSigId(null);
    setSigForm({
      name: `Signature ${signatures.length + 1}`,
      layout_key: 'classic_corporate',
      is_default: signatures.length === 0,
      fields_json: { ...EMPTY_SIG_FIELDS },
      socials_json: {
        linkedin: { enabled: true, url: 'https://linkedin.com/company/sellgym' },
        company_website: { enabled: true, url: 'https://www.sellgym.in' },
        custom_links: [],
      },
      style_json: { ...EMPTY_SIG_STYLE },
    });
  };

  const handleSaveSignature = async () => {
    if (!sigForm.name.trim()) {
      notify('Please give this signature a name', 'error');
      return;
    }
    setSavingSig(true);
    try {
      let saved;
      if (editingSigId) {
        saved = await api.patch(`/studio/signatures/${editingSigId}`, sigForm);
        notify('Signature updated cleanly', 'success');
      } else {
        saved = await api.post('/studio/signatures', sigForm);
        setEditingSigId(saved.id);
        notify('New email signature created', 'success');
      }
      await loadStudio();
    } catch (err) {
      notify(err?.message || 'Failed to save signature', 'error');
    } finally {
      setSavingSig(false);
    }
  };

  const handleSetDefaultSignature = async (sigId) => {
    try {
      if (sigId === null) {
        await api.post('/studio/signatures/clear-default', {});
        notify('Cleared account default signature', 'success');
      } else {
        await api.post(`/studio/signatures/${sigId}/set-default`, {});
        notify('Updated account default signature', 'success');
      }
      await loadStudio();
    } catch (err) {
      notify(err?.message || 'Failed to update default signature', 'error');
    }
  };

  const handleDeleteSignature = async (sig) => {
    const ok = await confirm(`Delete signature "${sig.name}"? Active campaigns using it preserve their snapshot.`);
    if (!ok) return;
    try {
      await api.del(`/studio/signatures/${sig.id}`);
      if (editingSigId === sig.id) resetSignatureForm();
      notify('Signature deleted', 'success');
      await loadStudio();
    } catch (err) {
      notify(err?.message || 'Failed to delete signature', 'error');
    }
  };

  const handleDuplicateSignature = async (sig) => {
    try {
      await api.post(`/studio/signatures/${sig.id}/duplicate`, {});
      notify(`Duplicated "${sig.name}"`, 'success');
      await loadStudio();
    } catch (err) {
      notify(err?.message || 'Failed to duplicate signature', 'error');
    }
  };

  const handleAssignInboxSig = async (inboxId, signatureId) => {
    try {
      await api.put(`/studio/inboxes/${inboxId}/signature`, {
        signature_id: signatureId ? Number(signatureId) : null,
      });
      setInboxAssignments((prev) => {
        const next = { ...prev };
        if (signatureId) next[inboxId] = Number(signatureId);
        else delete next[inboxId];
        return next;
      });
      notify('Updated inbox signature preference', 'success');
    } catch (err) {
      notify(err?.message || 'Failed to assign signature to inbox', 'error');
    }
  };

  const handleSigImageUpload = async (fieldKey, e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setUploadingAsset(fieldKey);
    try {
      const res = await api.upload('/studio/assets', file);
      setSigForm((prev) => ({
        ...prev,
        fields_json: { ...prev.fields_json, [fieldKey]: res.url },
      }));
      notify(`${fieldKey === 'photo_url' ? 'Profile photo' : 'Company logo'} uploaded`, 'success');
    } catch (err) {
      notify(err?.message || 'Image upload failed', 'error');
    } finally {
      setUploadingAsset('');
      e.target.value = '';
    }
  };

  const toggleSocial = (key) => {
    setSigForm((prev) => {
      const cur = prev.socials_json?.[key] || { enabled: false, url: '' };
      return {
        ...prev,
        socials_json: {
          ...prev.socials_json,
          [key]: { ...cur, enabled: !cur.enabled },
        },
      };
    });
  };

  const updateSocialUrl = (key, url) => {
    setSigForm((prev) => {
      const cur = prev.socials_json?.[key] || { enabled: true, url: '' };
      return {
        ...prev,
        socials_json: {
          ...prev.socials_json,
          [key]: { ...cur, url, enabled: cur.enabled ?? Boolean(url.trim()) },
        },
      };
    });
  };

  const addCustomLink = () => {
    setSigForm((prev) => {
      const existing = prev.socials_json?.custom_links || [];
      if (existing.length >= 6) return prev;
      return {
        ...prev,
        socials_json: {
          ...prev.socials_json,
          custom_links: [...existing, { label: 'Case Study', url: 'https://www.sellgym.in', enabled: true }],
        },
      };
    });
  };

  const updateCustomLink = (idx, patch) => {
    setSigForm((prev) => {
      const arr = [...(prev.socials_json?.custom_links || [])];
      arr[idx] = { ...arr[idx], ...patch };
      return { ...prev, socials_json: { ...prev.socials_json, custom_links: arr } };
    });
  };

  const removeCustomLink = (idx) => {
    setSigForm((prev) => {
      const arr = (prev.socials_json?.custom_links || []).filter((_, i) => i !== idx);
      return { ...prev, socials_json: { ...prev.socials_json, custom_links: arr } };
    });
  };

  return (
    <div className="min-h-0 flex-1 overflow-y-auto px-4 sm:px-6 lg:px-8 pt-5 pb-24">
      <div className="max-w-7xl mx-auto space-y-6">
        {/* Studio Banner Header */}
        <div className="rounded-2xl bg-gradient-to-r from-[#06183D] via-[#062056] to-[#0B2F70] text-white p-5 sm:p-6 shadow-lg border border-white/10 animate-fade-up">
          <div className="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4">
            <div className="min-w-0">
              <div className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full bg-[#84F500]/15 text-[#84F500] text-[11px] font-bold uppercase tracking-wider mb-2">
                <RiSparkling2Line size={14} /> SellGym Email Design Studio
              </div>
              <h1 className="text-xl sm:text-2xl lg:text-3xl font-bold tracking-tight">
                Craft Memorable Emails &amp; Branded Signatures
              </h1>
              <p className="text-xs sm:text-sm text-slate-300 mt-1 max-w-2xl leading-relaxed">
                10 universal, design-first email templates (minimal, editorial, modular, dual-column, visual &amp; motion) and 10 modular signature layouts engineered for Gmail, Outlook, and mobile.
              </p>
            </div>

            <div className="flex flex-wrap items-center gap-2 shrink-0">
              <div className="inline-flex flex-wrap rounded-xl bg-white/10 p-1 border border-white/15 w-full sm:w-auto">
                <button
                  type="button"
                  onClick={() => setActiveTab('templates')}
                  className={`flex-1 sm:flex-initial px-3.5 sm:px-4 py-2 rounded-lg text-xs sm:text-sm font-semibold transition flex items-center justify-center gap-1.5 ${
                    activeTab === 'templates'
                      ? 'bg-[#84F500] text-[#06183D] shadow-sm'
                      : 'text-white/85 hover:text-white hover:bg-white/10'
                  }`}
                >
                  <RiLayoutMasonryLine size={16} />
                  <span>Templates ({templates.length})</span>
                </button>
                <button
                  type="button"
                  onClick={() => setActiveTab('signatures')}
                  className={`flex-1 sm:flex-initial px-3.5 sm:px-4 py-2 rounded-lg text-xs sm:text-sm font-semibold transition flex items-center justify-center gap-1.5 ${
                    activeTab === 'signatures'
                      ? 'bg-[#84F500] text-[#06183D] shadow-sm'
                      : 'text-white/85 hover:text-white hover:bg-white/10'
                  }`}
                >
                  <RiQuillPenLine size={16} />
                  <span>Signatures ({signatures.length})</span>
                </button>
              </div>
            </div>
          </div>
        </div>

        {/* =================================================================== */}
        {/* TAB 1: EMAIL TEMPLATE STUDIO                                        */}
        {/* =================================================================== */}
        {activeTab === 'templates' && (
          <div className="space-y-5">
            {/* Toolbar: Search, Categories, Favorites, Recent, Create */}
            <Card className="p-3.5 sm:p-4">
              <div className="flex flex-col xl:flex-row xl:items-center justify-between gap-3">
                <div className="flex items-center gap-1.5 overflow-x-auto pb-1 xl:pb-0 no-scrollbar">
                  {(meta.categories?.length
                    ? meta.categories
                    : [
                        { key: 'all', label: 'All Designs' },
                        { key: 'minimal_editorial', label: 'Minimal & Editorial' },
                        { key: 'structured_modular', label: 'Brand & Modular' },
                        { key: 'visual_creative', label: 'Visual & Creative' },
                      ]
                  ).map((c) => (
                    <button
                      key={c.key}
                      type="button"
                      onClick={() => setCategory(c.key)}
                      className={`px-3 py-1.5 rounded-xl text-xs font-semibold transition whitespace-nowrap shrink-0 ${
                        category === c.key
                          ? 'bg-[#062056] text-white shadow-xs'
                          : 'bg-slate-100 text-slate-600 hover:bg-slate-200/80'
                      }`}
                    >
                      {c.label}
                    </button>
                  ))}
                </div>

                <div className="flex flex-wrap items-center gap-2">
                  <div className="relative flex-1 min-w-[160px] sm:flex-initial">
                    <RiSearchLine size={15} className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
                    <input
                      type="text"
                      value={searchQ}
                      onChange={(e) => setSearchQ(e.target.value)}
                      placeholder="Search templates..."
                      className="pl-8 pr-3 py-1.5 rounded-xl border border-slate-200 text-xs bg-slate-50 focus:bg-white w-full sm:w-48"
                    />
                  </div>

                  <button
                    type="button"
                    onClick={() => setFavoritesOnly((v) => !v)}
                    className={`px-3 py-1.5 rounded-xl border text-xs font-medium flex items-center gap-1 transition whitespace-nowrap ${
                      favoritesOnly
                        ? 'bg-rose-50 border-rose-300 text-rose-700'
                        : 'bg-white border-slate-200 text-slate-600 hover:bg-slate-50'
                    }`}
                  >
                    {favoritesOnly ? <RiHeartFill size={14} className="text-rose-500" /> : <RiHeartLine size={14} />}
                    Favorites
                  </button>

                  <button
                    type="button"
                    onClick={() => setRecentOnly((v) => !v)}
                    className={`px-3 py-1.5 rounded-xl border text-xs font-medium flex items-center gap-1 transition whitespace-nowrap ${
                      recentOnly
                        ? 'bg-emerald-50 border-emerald-300 text-emerald-700'
                        : 'bg-white border-slate-200 text-slate-600 hover:bg-slate-50'
                    }`}
                  >
                    <RiTimeLine size={14} />
                    Recently Used
                  </button>

                  <Button size="sm" onClick={() => openTemplateCustomizer(null)}>
                    <RiAddLine size={16} className="mr-1" /> New Custom
                  </Button>
                </div>
              </div>
            </Card>

            {loading ? (
              <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-5">
                {[1, 2, 3, 4, 5, 6].map((n) => (
                  <div key={n} className="h-80 rounded-2xl bg-slate-200/70 animate-pulse" />
                ))}
              </div>
            ) : filteredTemplates.length === 0 ? (
              <Card className="p-10 text-center">
                <p className="text-sm font-semibold text-slate-700">No templates match your filters.</p>
                <p className="text-xs text-slate-500 mt-1">Clear filters or create a custom email design from scratch.</p>
              </Card>
            ) : (
              <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-5">
                {filteredTemplates.map((tpl) => (
                  <Card
                    key={tpl.id}
                    variant="elevated"
                    className="p-0 overflow-hidden flex flex-col justify-between group"
                  >
                    {/* Edge-to-Edge Responsive Scaled Email Thumbnail */}
                    <div className="relative h-56 sm:h-60 bg-slate-100 border-b border-slate-200 overflow-hidden">
                      <ScaledEmailThumb
                        html={tpl.preview_html || tpl.html_template}
                        title={tpl.name}
                      />
                      {/* Top Left Badges */}
                      <div className="absolute top-2.5 left-2.5 flex flex-wrap gap-1.5 z-10">
                        <span className="px-2 py-0.5 rounded-full text-[10px] font-bold uppercase tracking-wide bg-[#06183D]/90 text-white backdrop-blur-xs">
                          {tpl.is_system ? 'Studio Pick' : 'Custom'}
                        </span>
                        {tpl.has_animation && (
                          <span className="px-2 py-0.5 rounded-full text-[10px] font-bold uppercase tracking-wide bg-[#84F500] text-[#06183D] shadow-xs">
                            Animated GIF
                          </span>
                        )}
                        {!tpl.has_animation && tpl.category === 'visual_creative' && (
                          <span className="px-2 py-0.5 rounded-full text-[10px] font-bold uppercase tracking-wide bg-amber-400 text-slate-900 shadow-xs">
                            Visual
                          </span>
                        )}
                      </div>
                      {/* Favorite Toggle */}
                      <button
                        type="button"
                        onClick={() => handleToggleFavorite(tpl)}
                        aria-label="Toggle favorite template"
                        className="absolute top-2.5 right-2.5 z-10 p-1.5 rounded-full bg-white/95 hover:bg-white shadow border border-slate-200 text-slate-600 transition"
                      >
                        {tpl.is_favorite ? (
                          <RiHeartFill size={15} className="text-rose-500" />
                        ) : (
                          <RiHeartLine size={15} />
                        )}
                      </button>
                    </div>

                    {/* Card Info & Actions */}
                    <div className="p-4 flex-1 flex flex-col justify-between gap-3">
                      <div className="min-w-0">
                        <div className="flex items-start justify-between gap-2">
                          <h3 className="text-base font-bold text-[#062056] truncate">{tpl.name}</h3>
                          <span className="text-[10px] font-semibold uppercase tracking-wider px-2 py-0.5 rounded-md bg-slate-100 text-slate-600 shrink-0">
                            {tpl.category.replace(/_/g, ' ')}
                          </span>
                        </div>
                        <p className="text-xs text-slate-600 mt-1 line-clamp-2">{tpl.description}</p>
                        <p className="text-[11px] text-slate-400 mt-2 truncate">
                          Subject: <span className="text-slate-600 font-medium">{tpl.subject_default}</span>
                        </p>
                      </div>

                      <div className="pt-3 border-t border-slate-100 flex flex-wrap items-center gap-1.5">
                        <Button
                          size="sm"
                          onClick={() =>
                            setPreviewConfig({
                              title: tpl.name,
                              subject: tpl.subject_default,
                              bodyHtml: tpl.design_json?.body_html || '',
                              previewText: tpl.preview_text || '',
                              templateId: tpl.id,
                              designJson: tpl.design_json,
                              signatureMode: signatures.some((s) => s.is_default) ? 'default' : 'none',
                              initialMode: 'combined',
                            })
                          }
                        >
                          <RiEyeLine size={14} className="mr-1" /> Preview &amp; Test
                        </Button>

                        <Button size="sm" variant="outline" onClick={() => openTemplateCustomizer(tpl)}>
                          <RiEditLine size={14} className="mr-1" /> Customize
                        </Button>

                        <button
                          type="button"
                          onClick={() => handleDuplicateTemplate(tpl)}
                          title="Duplicate template"
                          className="p-1.5 rounded-lg border border-slate-200 text-slate-600 hover:bg-slate-100"
                        >
                          <RiFileCopyLine size={15} />
                        </button>

                        {!tpl.is_system && (
                          <button
                            type="button"
                            onClick={() => handleDeleteTemplate(tpl)}
                            title="Delete custom template"
                            className="p-1.5 rounded-lg border border-rose-200 text-rose-600 hover:bg-rose-50 ml-auto"
                          >
                            <RiDeleteBinLine size={15} />
                          </button>
                        )}
                      </div>
                    </div>
                  </Card>
                ))}
              </div>
            )}
          </div>
        )}

        {/* =================================================================== */}
        {/* TAB 2: SIGNATURE STUDIO                                             */}
        {/* =================================================================== */}
        {activeTab === 'signatures' && (
          <div className="space-y-6">
            {/* Saved Signatures + Per-Inbox Assignment Row */}
            <div className="grid grid-cols-1 xl:grid-cols-3 gap-5">
              <Card className="xl:col-span-2 p-4 sm:p-5 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h2 className="text-base font-bold text-[#062056]">Your Branded Signatures</h2>
                    <p className="text-xs text-slate-500">Create unlimited signatures for reps, founders, or client workspaces.</p>
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    {signatures.some((s) => s.is_default) && (
                      <Button size="sm" variant="outline" onClick={() => handleSetDefaultSignature(null)}>
                        Clear Default
                      </Button>
                    )}
                    <Button size="sm" onClick={resetSignatureForm}>
                      <RiAddLine size={15} className="mr-1" /> New Signature
                    </Button>
                  </div>
                </div>

                {signatures.length === 0 ? (
                  <div className="rounded-xl border border-dashed border-slate-300 bg-slate-50 p-6 text-center">
                    <p className="text-sm font-medium text-slate-700">No signatures saved yet.</p>
                    <p className="text-xs text-slate-500 mt-1">Design your first signature below using any of the 10 layouts.</p>
                  </div>
                ) : (
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    {signatures.map((sig) => (
                      <div
                        key={sig.id}
                        className={`rounded-xl border p-3.5 transition ${
                          editingSigId === sig.id
                            ? 'border-[#062056] bg-[#062056]/[0.03] ring-2 ring-[#062056]/15'
                            : 'border-slate-200 bg-white hover:border-slate-300'
                        }`}
                      >
                        <div className="flex items-start justify-between gap-2">
                          <div className="min-w-0">
                            <div className="flex flex-wrap items-center gap-1.5">
                              <span className="text-sm font-bold text-[#062056] truncate">{sig.name}</span>
                              {sig.is_default && (
                                <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-emerald-100 text-emerald-700 shrink-0">
                                  Default
                                </span>
                              )}
                            </div>
                            <p className="text-[11px] text-slate-500 mt-0.5">
                              Layout: {sig.layout_key.replace(/_/g, ' ')}
                              {sig.assigned_inbox_ids?.length > 0 && ` · ${sig.assigned_inbox_ids.length} inbox(es)`}
                            </p>
                          </div>
                          <div className="flex items-center gap-1 shrink-0">
                            <button
                              type="button"
                              onClick={() => handleSetDefaultSignature(sig.is_default ? null : sig.id)}
                              title={sig.is_default ? 'Remove as default' : 'Set as account default'}
                              className="p-1.5 rounded-lg hover:bg-slate-100 text-amber-500"
                            >
                              {sig.is_default ? <RiStarFill size={16} /> : <RiStarLine size={16} />}
                            </button>
                            <button
                              type="button"
                              onClick={() => handleDuplicateSignature(sig)}
                              title="Duplicate signature"
                              className="p-1.5 rounded-lg hover:bg-slate-100 text-slate-600"
                            >
                              <RiFileCopyLine size={15} />
                            </button>
                            <button
                              type="button"
                              onClick={() => handleDeleteSignature(sig)}
                              title="Delete signature"
                              className="p-1.5 rounded-lg hover:bg-rose-50 text-rose-600"
                            >
                              <RiDeleteBinLine size={15} />
                            </button>
                          </div>
                        </div>
                        <div className="mt-3 flex flex-wrap items-center gap-2">
                          <Button size="sm" variant="outline" onClick={() => loadSignatureIntoEditor(sig)}>
                            <RiEditLine size={13} className="mr-1" /> Edit Design
                          </Button>
                          <Button
                            size="sm"
                            variant="outline"
                            onClick={() =>
                              setPreviewConfig({
                                title: `Signature: ${sig.name}`,
                                signatureMode: 'specific',
                                signatureId: sig.id,
                                initialMode: 'signature',
                              })
                            }
                          >
                            <RiEyeLine size={13} className="mr-1" /> Preview &amp; Test
                          </Button>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </Card>

              {/* Per-Inbox Signature Assignment */}
              <Card className="p-4 sm:p-5 space-y-3">
                <div>
                  <h2 className="text-base font-bold text-[#062056]">Inbox Assignments</h2>
                  <p className="text-xs text-slate-500">Assign a specific default signature per connected sending inbox.</p>
                </div>
                {inboxes.length === 0 ? (
                  <p className="text-xs text-slate-500 py-4">No connected inboxes found yet.</p>
                ) : (
                  <div className="space-y-2.5 max-h-60 overflow-y-auto pr-1">
                    {inboxes.map((ib) => (
                      <div key={ib.id} className="rounded-xl border border-slate-200 p-2.5 bg-slate-50/70">
                        <div className="text-xs font-semibold text-slate-700 truncate mb-1.5">{ib.email}</div>
                        <select
                          value={inboxAssignments[ib.id] || ''}
                          onChange={(e) => handleAssignInboxSig(ib.id, e.target.value)}
                          className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-700"
                        >
                          <option value="">Use Account Default / None</option>
                          {signatures.map((s) => (
                            <option key={s.id} value={s.id}>
                              {s.name} ({s.layout_key.replace(/_/g, ' ')})
                            </option>
                          ))}
                        </select>
                      </div>
                    ))}
                  </div>
                )}
              </Card>
            </div>

            {/* Interactive Signature Builder (10 Unique Layouts + 8 Socials + Live Preview) */}
            <div className="grid grid-cols-1 xl:grid-cols-12 gap-5 items-start">
              {/* Left Configurator */}
              <Card className="xl:col-span-7 p-4 sm:p-5 space-y-5">
                <div className="flex flex-wrap items-center justify-between gap-2 pb-3 border-b border-slate-200">
                  <div>
                    <h2 className="text-base sm:text-lg font-bold text-[#062056]">
                      {editingSigId ? `Editing "${sigForm.name}"` : 'Create New Email Signature'}
                    </h2>
                    <p className="text-xs text-slate-500">Choose one of 10 unique table-safe layouts and customize every block.</p>
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <Button
                      size="sm"
                      variant="outline"
                      onClick={() =>
                        setPreviewConfig({
                          title: `Signature: ${sigForm.name}`,
                          signatureMode: 'specific',
                          signatureData: {
                            layout_key: sigForm.layout_key,
                            fields_json: sigForm.fields_json,
                            socials_json: sigForm.socials_json,
                            style_json: sigForm.style_json,
                          },
                          initialMode: 'signature',
                        })
                      }
                    >
                      <RiEyeLine size={14} className="mr-1" /> Full Preview &amp; Test
                    </Button>
                    <Button size="sm" onClick={handleSaveSignature} disabled={savingSig}>
                      <RiCheckLine size={15} className="mr-1" />
                      {savingSig ? 'Saving...' : editingSigId ? 'Save Signature' : 'Create Signature'}
                    </Button>
                  </div>
                </div>

                {/* Step A: Signature Name + 10 Layout Selector */}
                <div className="space-y-3">
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 items-center">
                    <div>
                      <label className="block text-xs font-semibold text-slate-700 mb-1">Signature Name</label>
                      <input
                        type="text"
                        value={sigForm.name}
                        onChange={(e) => setSigForm((prev) => ({ ...prev, name: e.target.value }))}
                        className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
                        placeholder="Founder Outbound Signature"
                      />
                    </div>
                    <label className="flex items-center gap-2 sm:pt-5 cursor-pointer select-none">
                      <input
                        type="checkbox"
                        checked={Boolean(sigForm.is_default)}
                        onChange={(e) => setSigForm((prev) => ({ ...prev, is_default: e.target.checked }))}
                        className="rounded border-slate-300 text-[#062056] w-4 h-4"
                      />
                      <span className="text-xs font-semibold text-slate-700">Set as default signature for all campaigns</span>
                    </label>
                  </div>

                  <div>
                    <label className="block text-xs font-semibold text-slate-700 mb-2">
                      Select Signature Layout (10 Distinct Templates)
                    </label>
                    <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-5 gap-2">
                      {(meta.signature_layouts || []).map((lay) => {
                        const active = sigForm.layout_key === lay.layout_key;
                        return (
                          <button
                            key={lay.layout_key}
                            type="button"
                            onClick={() => setSigForm((prev) => ({ ...prev, layout_key: lay.layout_key }))}
                            className={`text-left p-2.5 rounded-xl border transition ${
                              active
                                ? 'border-[#062056] bg-[#062056] text-white shadow-sm'
                                : 'border-slate-200 bg-slate-50/70 text-slate-700 hover:bg-slate-100'
                            }`}
                          >
                            <div className="text-xs font-bold leading-tight">{lay.name}</div>
                            <div className={`text-[10px] mt-1 line-clamp-2 ${active ? 'text-slate-300' : 'text-slate-500'}`}>
                              {lay.description}
                            </div>
                          </button>
                        );
                      })}
                    </div>
                  </div>
                </div>

                {/* Step B: Identity, Contact & Media Uploads */}
                <div className="space-y-3 pt-2 border-t border-slate-200">
                  <h3 className="text-xs font-bold uppercase tracking-wider text-slate-500">Contact &amp; Brand Identity</h3>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    {[
                      ['full_name', 'Full Name', 'Alex Rivera'],
                      ['job_title', 'Job Title / Designation', 'VP of Growth'],
                      ['company', 'Company Name', 'SellGym'],
                      ['email', 'Email Address', 'alex@sellgym.in'],
                      ['phone', 'Phone / Mobile', '+1 415 555 0148'],
                      ['website', 'Website URL', 'https://www.sellgym.in'],
                      ['location', 'Office / Location', 'San Francisco, CA'],
                      ['cta_label', 'Optional CTA Button Label', 'Book a 15-min Intro'],
                      ['cta_url', 'Optional CTA Link URL', 'https://www.sellgym.in/demo'],
                      ['custom_text', 'Custom Tagline / Compliance Note', 'ISO-27001 verified workflow'],
                    ].map(([key, label, ph]) => (
                      <div key={key}>
                        <label className="block text-[11px] font-medium text-slate-600 mb-1">{label}</label>
                        <input
                          type="text"
                          value={sigForm.fields_json[key] || ''}
                          onChange={(e) =>
                            setSigForm((prev) => ({
                              ...prev,
                              fields_json: { ...prev.fields_json, [key]: e.target.value },
                            }))
                          }
                          placeholder={ph}
                          className="w-full rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs"
                        />
                      </div>
                    ))}
                  </div>

                  <div>
                    <label className="block text-[11px] font-medium text-slate-600 mb-1">Short Bio / Description</label>
                    <input
                      type="text"
                      value={sigForm.fields_json.description || ''}
                      onChange={(e) =>
                        setSigForm((prev) => ({
                          ...prev,
                          fields_json: { ...prev.fields_json, description: e.target.value },
                        }))
                      }
                      placeholder="Helping B2B teams convert outbound into pipeline."
                      className="w-full rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs"
                    />
                  </div>

                  {/* Photo & Logo Persistent Postgres Uploads */}
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    <div>
                      <label className="block text-[11px] font-medium text-slate-600 mb-1">Profile Photo</label>
                      <div className="flex gap-1.5">
                        <input
                          type="text"
                          value={sigForm.fields_json.photo_url || ''}
                          onChange={(e) =>
                            setSigForm((prev) => ({
                              ...prev,
                              fields_json: { ...prev.fields_json, photo_url: e.target.value },
                            }))
                          }
                          placeholder="Upload or paste image URL..."
                          className="flex-1 min-w-0 rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs"
                        />
                        <input
                          ref={photoInputRef}
                          type="file"
                          accept="image/png,image/jpeg,image/webp"
                          onChange={(e) => handleSigImageUpload('photo_url', e)}
                          className="hidden"
                        />
                        <Button
                          type="button"
                          size="sm"
                          variant="outline"
                          disabled={uploadingAsset === 'photo_url'}
                          onClick={() => photoInputRef.current?.click()}
                        >
                          <RiUploadCloud2Line size={14} className="mr-1" />
                          {uploadingAsset === 'photo_url' ? '...' : 'Upload'}
                        </Button>
                      </div>
                    </div>
                    <div>
                      <label className="block text-[11px] font-medium text-slate-600 mb-1">Company Logo</label>
                      <div className="flex gap-1.5">
                        <input
                          type="text"
                          value={sigForm.fields_json.logo_url || ''}
                          onChange={(e) =>
                            setSigForm((prev) => ({
                              ...prev,
                              fields_json: { ...prev.fields_json, logo_url: e.target.value },
                            }))
                          }
                          placeholder="Upload or paste logo URL..."
                          className="flex-1 min-w-0 rounded-lg border border-slate-200 px-2.5 py-1.5 text-xs"
                        />
                        <input
                          ref={logoInputRef}
                          type="file"
                          accept="image/png,image/jpeg,image/webp"
                          onChange={(e) => handleSigImageUpload('logo_url', e)}
                          className="hidden"
                        />
                        <Button
                          type="button"
                          size="sm"
                          variant="outline"
                          disabled={uploadingAsset === 'logo_url'}
                          onClick={() => logoInputRef.current?.click()}
                        >
                          <RiUploadCloud2Line size={14} className="mr-1" />
                          {uploadingAsset === 'logo_url' ? '...' : 'Upload'}
                        </Button>
                      </div>
                    </div>
                  </div>
                </div>

                {/* Step C: Social Media Platforms (All 8 + Custom Links + Styles) */}
                <div className="space-y-3 pt-2 border-t border-slate-200">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h3 className="text-xs font-bold uppercase tracking-wider text-slate-500">
                      Social Icons &amp; Custom Links
                    </h3>
                    <Button type="button" size="sm" variant="outline" onClick={addCustomLink}>
                      <RiAddLine size={14} className="mr-1" /> Add Custom Link
                    </Button>
                  </div>

                  {/* Icon Styling & Alignment */}
                  <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5 bg-slate-50 p-3 rounded-xl border border-slate-200">
                    <div>
                      <label className="block text-[10px] font-semibold text-slate-500 mb-1">Icon Shape Style</label>
                      <select
                        value={sigForm.style_json.icon_style || 'rounded_brand'}
                        onChange={(e) =>
                          setSigForm((prev) => ({
                            ...prev,
                            style_json: { ...prev.style_json, icon_style: e.target.value },
                          }))
                        }
                        className="w-full rounded-lg border border-slate-200 bg-white px-2 py-1 text-xs"
                      >
                        <option value="rounded_brand">Rounded Brand Badges</option>
                        <option value="solid_square">Solid Square Icons</option>
                        <option value="pill_outline">Monochrome Light Pill</option>
                        <option value="minimal_dark">Minimal Dark Icons</option>
                      </select>
                    </div>
                    <div>
                      <label className="block text-[10px] font-semibold text-slate-500 mb-1">Icon Alignment</label>
                      <select
                        value={sigForm.style_json.icon_alignment || 'left'}
                        onChange={(e) =>
                          setSigForm((prev) => ({
                            ...prev,
                            style_json: { ...prev.style_json, icon_alignment: e.target.value },
                          }))
                        }
                        className="w-full rounded-lg border border-slate-200 bg-white px-2 py-1 text-xs"
                      >
                        <option value="left">Left</option>
                        <option value="center">Center</option>
                        <option value="right">Right</option>
                      </select>
                    </div>
                    <div>
                      <label className="block text-[10px] font-semibold text-slate-500 mb-1">Signature Primary</label>
                      <div className="flex items-center gap-1.5 bg-white border border-slate-200 rounded-lg px-2 py-0.5">
                        <input
                          type="color"
                          value={sigForm.style_json.primary_color || '#062056'}
                          onChange={(e) =>
                            setSigForm((prev) => ({
                              ...prev,
                              style_json: { ...prev.style_json, primary_color: e.target.value },
                            }))
                          }
                          className="w-5 h-5 border-0 p-0 cursor-pointer"
                        />
                        <span className="text-[11px] font-mono text-slate-600">{sigForm.style_json.primary_color}</span>
                      </div>
                    </div>
                    <div>
                      <label className="block text-[10px] font-semibold text-slate-500 mb-1">Custom Icon Color</label>
                      <div className="flex items-center gap-1.5 bg-white border border-slate-200 rounded-lg px-2 py-0.5">
                        <input
                          type="color"
                          value={sigForm.style_json.custom_icon_color || '#062056'}
                          onChange={(e) =>
                            setSigForm((prev) => ({
                              ...prev,
                              style_json: { ...prev.style_json, custom_icon_color: e.target.value },
                            }))
                          }
                          className="w-5 h-5 border-0 p-0 cursor-pointer"
                        />
                        <button
                          type="button"
                          onClick={() =>
                            setSigForm((prev) => ({
                              ...prev,
                              style_json: { ...prev.style_json, custom_icon_color: '' },
                            }))
                          }
                          className="text-[10px] text-slate-500 hover:text-slate-800 ml-auto"
                        >
                          {sigForm.style_json.custom_icon_color ? 'Reset' : 'Brand'}
                        </button>
                      </div>
                    </div>
                  </div>

                  {/* 8 Platform URL Inputs + Enable Toggles */}
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                    {(meta.social_platforms || []).map((p) => {
                      const entry = sigForm.socials_json?.[p.key] || { enabled: false, url: '' };
                      return (
                        <div key={p.key} className="rounded-xl border border-slate-200 p-2.5 bg-white space-y-1.5">
                          <div className="flex items-center justify-between">
                            <span className="text-xs font-semibold text-slate-700">{p.label}</span>
                            <label className="inline-flex items-center gap-1.5 cursor-pointer text-[11px] text-slate-600">
                              <input
                                type="checkbox"
                                checked={Boolean(entry.enabled)}
                                onChange={() => toggleSocial(p.key)}
                                className="rounded border-slate-300 text-[#062056]"
                              />
                              Show
                            </label>
                          </div>
                          <input
                            type="url"
                            value={entry.url || ''}
                            onChange={(e) => updateSocialUrl(p.key, e.target.value)}
                            placeholder={p.placeholder}
                            className="w-full rounded-lg border border-slate-200 px-2 py-1 text-xs"
                          />
                        </div>
                      );
                    })}
                  </div>

                  {/* Custom Social/Portfolio Links */}
                  {(sigForm.socials_json?.custom_links || []).length > 0 && (
                    <div className="space-y-2 pt-1">
                      {(sigForm.socials_json.custom_links || []).map((cl, idx) => (
                        <div key={idx} className="flex flex-wrap items-center gap-2 rounded-xl border border-slate-200 p-2 bg-slate-50">
                          <input
                            type="text"
                            value={cl.label || ''}
                            onChange={(e) => updateCustomLink(idx, { label: e.target.value })}
                            placeholder="Label (e.g. Portfolio)"
                            className="w-36 rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-xs"
                          />
                          <input
                            type="url"
                            value={cl.url || ''}
                            onChange={(e) => updateCustomLink(idx, { url: e.target.value })}
                            placeholder="https://..."
                            className="flex-1 min-w-[160px] rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-xs"
                          />
                          <label className="text-xs text-slate-600 flex items-center gap-1">
                            <input
                              type="checkbox"
                              checked={Boolean(cl.enabled)}
                              onChange={(e) => updateCustomLink(idx, { enabled: e.target.checked })}
                            />
                            Show
                          </label>
                          <button
                            type="button"
                            onClick={() => removeCustomLink(idx)}
                            className="p-1 rounded-lg text-rose-600 hover:bg-rose-50"
                          >
                            <RiCloseLine size={16} />
                          </button>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </Card>

              {/* Right Live Rendered Signature Preview Pane */}
              <div className="xl:col-span-5 xl:sticky xl:top-5 space-y-4">
                <Card className="p-4 sm:p-5">
                  <div className="flex items-center justify-between gap-2 mb-3">
                    <div className="min-w-0">
                      <h3 className="text-sm font-bold text-[#062056] flex items-center gap-1.5">
                        <RiPaletteLine size={16} className="text-emerald-600 shrink-0" />
                        <span>Live Signature Preview</span>
                      </h3>
                      <p className="text-[11px] text-slate-500">
                        Gmail &amp; Outlook safe HTML table layout with @2x PNG social icons.
                      </p>
                    </div>
                    <span className="px-2 py-0.5 rounded-md bg-emerald-50 text-emerald-700 text-[10px] font-bold uppercase shrink-0">
                      {sigForm.layout_key.replace(/_/g, ' ')}
                    </span>
                  </div>

                  <div className="rounded-xl border border-slate-200 overflow-hidden bg-white shadow-inner">
                    <div className="px-3 py-2 bg-slate-50 border-b border-slate-200 text-[11px] text-slate-500">
                      Message Footer Placement Preview
                    </div>
                    <iframe
                      title="Live Signature Preview"
                      sandbox="allow-same-origin"
                      srcDoc={buildSigPreviewSrcDoc(sigLiveHtml)}
                      className="w-full h-[270px] sm:h-[300px] border-0 block"
                    />
                  </div>
                </Card>
              </div>
            </div>
          </div>
        )}
      </div>

      {/* =================================================================== */}
      {/* MODAL: VISUAL TEMPLATE CUSTOMIZER (Portaled to document.body)       */}
      {/* =================================================================== */}
      {editingTpl && typeof document !== 'undefined' && createPortal(
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Customize Email Template"
          onMouseDown={(e) => {
            if (e.target === e.currentTarget) setEditingTpl(null);
          }}
          className="fixed inset-0 z-[9995] bg-slate-950/65 backdrop-blur-xs flex items-center justify-center p-2 sm:p-4 md:p-6"
        >
          <div className="bg-white rounded-2xl shadow-2xl border border-slate-200 w-full max-w-5xl h-[92dvh] sm:h-auto sm:max-h-[90dvh] flex flex-col overflow-hidden">
            <div className="shrink-0 flex items-center justify-between gap-3 px-4 sm:px-5 py-3.5 bg-[#06183D] text-white">
              <div className="min-w-0">
                <h3 className="text-sm sm:text-base font-semibold truncate">
                  {editingTpl.isNew
                    ? 'Create Custom Email Template'
                    : editingTpl.is_system
                    ? `Customize "${editingTpl.name}"`
                    : `Edit "${editingTpl.name}"`}
                </h3>
                <p className="text-[11px] sm:text-xs text-slate-300 truncate">
                  {editingTpl.is_system
                    ? 'System presets stay safe — customizing saves a private copy into your library.'
                    : 'Changes save directly to your custom library. Campaigns keep independent snapshots.'}
                </p>
              </div>
              <button
                type="button"
                onClick={() => setEditingTpl(null)}
                aria-label="Close customizer"
                className="p-1.5 rounded-lg text-slate-300 hover:text-white hover:bg-white/10 shrink-0"
              >
                <RiCloseLine size={20} />
              </button>
            </div>

            <div className="flex-1 min-h-0 overflow-y-auto p-4 sm:p-5 space-y-4">
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                <div>
                  <label className="block text-xs font-semibold text-slate-700 mb-1">Template Name</label>
                  <input
                    type="text"
                    value={tplForm.name}
                    onChange={(e) => setTplForm((p) => ({ ...p, name: e.target.value }))}
                    className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
                  />
                </div>
                <div>
                  <label className="block text-xs font-semibold text-slate-700 mb-1">Category</label>
                  <select
                    value={tplForm.category}
                    onChange={(e) => setTplForm((p) => ({ ...p, category: e.target.value }))}
                    className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm bg-white"
                  >
                    {(meta.categories || []).filter((c) => c.key !== 'all').length > 0 ? (
                      meta.categories
                        .filter((c) => c.key !== 'all')
                        .map((c) => (
                          <option key={c.key} value={c.key}>
                            {c.label}
                          </option>
                        ))
                    ) : (
                      <>
                        <option value="minimal_editorial">Minimal &amp; Editorial</option>
                        <option value="structured_modular">Brand &amp; Modular</option>
                        <option value="visual_creative">Visual &amp; Creative</option>
                      </>
                    )}
                  </select>
                </div>
                <div>
                  <label className="block text-xs font-semibold text-slate-700 mb-1">Short Description</label>
                  <input
                    type="text"
                    value={tplForm.description}
                    onChange={(e) => setTplForm((p) => ({ ...p, description: e.target.value }))}
                    className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm"
                  />
                </div>
              </div>

              <EmailVisualEditor
                subject={tplForm.subject_default}
                onSubjectChange={(v) => setTplForm((p) => ({ ...p, subject_default: v }))}
                previewText={tplForm.preview_text}
                onPreviewTextChange={(v) => setTplForm((p) => ({ ...p, preview_text: v }))}
                designJson={tplForm.design_json}
                onDesignChange={(dj) => setTplForm((p) => ({ ...p, design_json: dj }))}
                bodyHtml={tplForm.body_html}
                onBodyHtmlChange={(bh) => setTplForm((p) => ({ ...p, body_html: bh }))}
              />
            </div>

            <div className="shrink-0 px-4 sm:px-5 py-3 bg-slate-50 border-t border-slate-200 flex flex-wrap items-center justify-between gap-2">
              <Button
                size="sm"
                variant="outline"
                onClick={() =>
                  setPreviewConfig({
                    title: `Preview: ${tplForm.name}`,
                    subject: tplForm.subject_default,
                    bodyHtml: tplForm.body_html,
                    previewText: tplForm.preview_text,
                    designJson: { ...tplForm.design_json, body_html: tplForm.body_html },
                    signatureMode: signatures.some((s) => s.is_default) ? 'default' : 'none',
                    initialMode: 'combined',
                  })
                }
              >
                <RiEyeLine size={14} className="mr-1" /> Live Desktop/Mobile Preview
              </Button>

              <div className="flex items-center gap-2 ml-auto">
                <Button size="sm" variant="outline" onClick={() => setEditingTpl(null)}>
                  Cancel
                </Button>
                <Button size="sm" onClick={handleSaveTemplate} disabled={savingTpl}>
                  <RiCheckLine size={14} className="mr-1" />
                  {savingTpl ? 'Saving...' : 'Save Template'}
                </Button>
              </div>
            </div>
          </div>
        </div>,
        document.body
      )}

      {/* Global Live Preview & Send Test Email Modal */}
      <StudioPreviewModal
        open={Boolean(previewConfig)}
        onClose={() => setPreviewConfig(null)}
        inboxes={inboxes}
        {...(previewConfig || {})}
      />
    </div>
  );
}
