import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Navigate, useNavigate } from 'react-router-dom';
import {
  RiComputerLine,
  RiSmartphoneLine,
  RiFileCopyLine,
  RiCodeSSlashLine,
  RiSendPlaneLine,
  RiRefreshLine,
  RiSparkling2Line,
  RiCheckLine,
  RiAlertLine,
  RiShieldKeyholeLine,
  RiEyeLine,
} from 'react-icons/ri';
import { api } from '../api';
import { useAuth } from '../context/AuthContext';
import { useNotify } from '../context/NotificationContext';

const MERGE_TAGS = ['{{name}}', '{{companyname}}'];

function copyTextFallback(text) {
  const textarea = document.createElement('textarea');
  textarea.value = text;
  textarea.setAttribute('readonly', '');
  textarea.style.position = 'fixed';
  textarea.style.opacity = '0';
  document.body.appendChild(textarea);
  textarea.select();
  const ok = document.execCommand('copy');
  document.body.removeChild(textarea);
  return ok;
}

async function copyToClipboard(text) {
  if (navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      return copyTextFallback(text);
    }
  }
  return copyTextFallback(text);
}

function validateRawBeforeCopy(subject, html) {
  const issues = [];
  if (!String(subject || '').trim()) {
    issues.push('Subject line is empty.');
  }
  if (!String(html || '').trim()) {
    issues.push('HTML output is not ready yet.');
  }
  const lower = String(html || '').toLowerCase();
  if (lower.includes('<script') || lower.includes('javascript:')) {
    issues.push('Standalone HTML cannot contain scripts or javascript: URLs.');
  }
  const braceMatches = [...String(subject || '').matchAll(/\{\{[^{}]*\}\}|\{[^{}]*\}/g)];
  for (const m of braceMatches) {
    if (!MERGE_TAGS.includes(m[0])) {
      issues.push(`Unsupported variable syntax in subject: ${m[0]}`);
    }
  }
  return issues;
}

const ORDERED_SEQUENCE_TEMPLATE_IDS = [
  { id: 'reply-first-founder-note', label: '1. Simple Founder Question (High Reply)', defaultWait: 0 },
  { id: 'animated-brand-showcase', label: '2. 3-Pane Animated Brand Studio', defaultWait: 3 },
  { id: 'country-festival-engine', label: '3. Country-Wise Festival Greetings', defaultWait: 4 },
  { id: 'invoice-followup-helper', label: '4. Polite Payment Follow-Ups', defaultWait: 4 },
  { id: 'visual-flow-optout-trust', label: '5. Visual Sequences + Opt-Out Trust', defaultWait: 4 },
  { id: 'live-autopilot-proof', label: '6. Live Autopilot Proof', defaultWait: 5 },
  { id: 'cut-outbound-bill', label: '7. Cut Your Outbound Bill', defaultWait: 5 },
  { id: 'trial-nudge-14d', label: '8. 14-Day Trial Nudge', defaultWait: 6 },
];

export default function AdminMarketingTemplates() {
  const { user } = useAuth();
  const notify = useNotify();
  const navigate = useNavigate();

  const isAdmin = Boolean(user?.is_super_admin || user?.is_admin);

  const [templates, setTemplates] = useState([]);
  const [defaultsRendered, setDefaultsRendered] = useState({});
  const [defaultsPreview, setDefaultsPreview] = useState({});
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');

  const [selectedId, setSelectedId] = useState('');
  const [subject, setSubject] = useState('');
  const [fields, setFields] = useState({});

  const [viewport, setViewport] = useState('desktop'); // 'desktop' | 'mobile'
  const [sampleMode, setSampleMode] = useState(false);
  const [sampleName, setSampleName] = useState('Alex');
  const [sampleCompany, setSampleCompany] = useState('Apex Digital');

  const [previewSubject, setPreviewSubject] = useState('');
  const [previewHtml, setPreviewHtml] = useState('');
  const [copySubject, setCopySubject] = useState('');
  const [copyHtml, setCopyHtml] = useState('');
  const [validation, setValidation] = useState({ valid: true, errors: [], warnings: [], merge_tags_found: [] });
  const [rendering, setRendering] = useState(false);
  const [copiedKey, setCopiedKey] = useState('');
  const [showCampaignModal, setShowCampaignModal] = useState(false);
  const [campaignsList, setCampaignsList] = useState([]);
  const [loadingCampaigns, setLoadingCampaigns] = useState(false);
  const [selectedCampaignId, setSelectedCampaignId] = useState('');
  const [applyMode, setApplyMode] = useState('all8'); // 'all8' | 'single'
  const [replaceExisting, setReplaceExisting] = useState(false);
  const [singleWaitDays, setSingleWaitDays] = useState(0);
  const [stepWaits, setStepWaits] = useState({
    'reply-first-founder-note': 0,
    'animated-brand-showcase': 3,
    'country-festival-engine': 4,
    'invoice-followup-helper': 4,
    'visual-flow-optout-trust': 4,
    'live-autopilot-proof': 5,
    'cut-outbound-bill': 5,
    'trial-nudge-14d': 6,
  });
  const [applyingToCampaign, setApplyingToCampaign] = useState(false);

  const renderSeqRef = useRef(0);
  const debounceRef = useRef(null);
  const isDirtyRef = useRef(false);
  const skipNextAutoRenderRef = useRef(false);

  const activeTemplate = useMemo(
    () => templates.find((t) => t.id === selectedId) || null,
    [templates, selectedId],
  );

  const selectTemplate = useCallback(
    (tpl, defaultRenderedMap = defaultsRendered, defaultPreviewMap = defaultsPreview) => {
      if (!tpl) return;
      skipNextAutoRenderRef.current = !sampleMode;
      isDirtyRef.current = false;
      setSelectedId(tpl.id);
      setSubject(tpl.default_subject || '');
      setFields({ ...(tpl.default_fields || {}) });
      const preCopy = defaultRenderedMap?.[tpl.id];
      const prePrev = defaultPreviewMap?.[tpl.id] || preCopy;
      if (prePrev) {
        setPreviewSubject(prePrev.subject || tpl.default_subject || '');
        setPreviewHtml(prePrev.html || '');
      }
      if (preCopy) {
        setCopySubject(preCopy.subject || tpl.default_subject || '');
        setCopyHtml(preCopy.html || '');
        setValidation(preCopy.validation || { valid: true, errors: [], warnings: [], merge_tags_found: [] });
      }
    },
    [defaultsPreview, defaultsRendered, sampleMode],
  );

  useEffect(() => {
    if (!isAdmin) return undefined;
    let cancelled = false;
    setLoading(true);
    api
      .get('/admin/marketing-templates')
      .then((res) => {
        if (cancelled) return;
        const list = res?.templates || [];
        const renderedMap = res?.defaults_rendered || {};
        const previewMap = res?.defaults_preview || renderedMap;
        setTemplates(list);
        setDefaultsRendered(renderedMap);
        setDefaultsPreview(previewMap);
        if (res?.sample_defaults) {
          setSampleName(res.sample_defaults.name || 'Alex');
          setSampleCompany(res.sample_defaults.companyname || 'Apex Digital');
        }
        if (list.length > 0) {
          selectTemplate(list[0], renderedMap, previewMap);
        }
        setLoadError('');
      })
      .catch((err) => {
        if (!cancelled) {
          setLoadError(err?.message || 'Unable to load marketing templates');
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [isAdmin]); // eslint-disable-line react-hooks/exhaustive-deps

  const runServerRender = useCallback(
    async ({ id, subj, fld, useSample, sName, sCompany }) => {
      if (!id) return null;
      const reqSeq = ++renderSeqRef.current;
      setRendering(true);
      try {
        const res = await api.post('/admin/marketing-templates/render', {
          template_id: id,
          subject: subj,
          fields: fld,
          sample_mode: Boolean(useSample),
          sample_name: sName,
          sample_company: sCompany,
        });
        if (reqSeq === renderSeqRef.current) {
          setPreviewSubject(res.preview_subject || '');
          setPreviewHtml(res.preview_html || '');
          setCopySubject(res.copy_subject || '');
          setCopyHtml(res.copy_html || '');
          if (res.validation) setValidation(res.validation);
        }
        return res;
      } catch (err) {
        if (reqSeq === renderSeqRef.current) {
          notify({ type: 'error', message: err?.message || 'Failed to render template' });
        }
        return null;
      } finally {
        if (reqSeq === renderSeqRef.current) setRendering(false);
      }
    },
    [notify],
  );

  // Trigger instant debounced preview + validation whenever editable inputs or preview toggles change.
  useEffect(() => {
    if (!isAdmin || !selectedId) return undefined;
    if (skipNextAutoRenderRef.current) {
      skipNextAutoRenderRef.current = false;
      return undefined;
    }
    isDirtyRef.current = true;
    if (debounceRef.current) clearTimeout(debounceRef.current);
    debounceRef.current = setTimeout(() => {
      debounceRef.current = null;
      isDirtyRef.current = false;
      runServerRender({
        id: selectedId,
        subj: subject,
        fld: fields,
        useSample: sampleMode,
        sName: sampleName,
        sCompany: sampleCompany,
      });
    }, 90);
    return () => {
      if (debounceRef.current) {
        clearTimeout(debounceRef.current);
        debounceRef.current = null;
      }
    };
  }, [isAdmin, selectedId, subject, fields, sampleMode, sampleName, sampleCompany, runServerRender]);

  // Hard client-side guard matching unknown-route behavior
  if (!user || !isAdmin) {
    return <Navigate to="/dashboard" replace />;
  }

  const flashCopied = (key) => {
    setCopiedKey(key);
    setTimeout(() => setCopiedKey((curr) => (curr === key ? '' : curr)), 1800);
  };

  const handleCopySubject = async () => {
    const rawSubject = subject;
    const localIssues = validateRawBeforeCopy(rawSubject, copyHtml || 'ok');
    if (localIssues.length > 0 || !validation.valid) {
      notify({ type: 'error', message: localIssues[0] || validation.errors?.[0] || 'Fix validation errors before copying.' });
      return;
    }
    const ok = await copyToClipboard(rawSubject);
    if (ok) {
      flashCopied('subject');
      notify({ type: 'success', message: 'Subject copied with merge tags preserved.' });
    } else {
      notify({ type: 'error', message: 'Clipboard access blocked by browser.' });
    }
  };

  const handleCopyHtml = async () => {
    // Always preserve raw {{name}} / {{companyname}} — never copy sample values.
    let targetSubject = copySubject;
    let targetHtml = copyHtml;
    let targetValidation = validation;

    if (debounceRef.current || isDirtyRef.current) {
      if (debounceRef.current) {
        clearTimeout(debounceRef.current);
        debounceRef.current = null;
      }
      isDirtyRef.current = false;
      const latest = await runServerRender({
        id: selectedId,
        subj: subject,
        fld: fields,
        useSample: sampleMode,
        sName: sampleName,
        sCompany: sampleCompany,
      });
      if (latest) {
        targetSubject = latest.copy_subject;
        targetHtml = latest.copy_html;
        targetValidation = latest.validation || targetValidation;
      }
    }

    const localIssues = validateRawBeforeCopy(targetSubject, targetHtml);
    if (localIssues.length > 0 || !targetValidation?.valid) {
      notify({
        type: 'error',
        message: localIssues[0] || targetValidation?.errors?.[0] || 'Fix validation errors before copying HTML.',
      });
      return;
    }

    const ok = await copyToClipboard(targetHtml);
    if (ok) {
      flashCopied('html');
      notify({
        type: 'success',
        message: 'Ready-to-Send standalone HTML copied (merge tags preserved).',
      });
    } else {
      notify({ type: 'error', message: 'Clipboard access blocked by browser.' });
    }
  };

  const handleLoadIntoCampaign = async () => {
    let targetSubject = copySubject || subject;
    let targetHtml = copyHtml;
    if (!targetHtml || debounceRef.current) {
      const latest = await runServerRender({
        id: selectedId,
        subj: subject,
        fld: fields,
        useSample: false,
        sName: sampleName,
        sCompany: sampleCompany,
      });
      if (latest) {
        targetSubject = latest.copy_subject;
        targetHtml = latest.copy_html;
      }
    }
    if (!targetHtml) return;
    navigate('/admin/email-marketing', {
      state: {
        loadMarketingTemplate: {
          name: `${activeTemplate?.name || 'Marketing Campaign'} Draft`,
          subject: targetSubject,
          preheader: fields.headline || '',
          html_body: targetHtml,
        },
      },
    });
  };

  const openCampaignModal = async () => {
    setShowCampaignModal(true);
    setLoadingCampaigns(true);
    try {
      const res = await api.get('/campaigns?page=1&page_size=100');
      const list = Array.isArray(res) ? res : (res?.items || []);
      setCampaignsList(list);
      if (list.length > 0 && !selectedCampaignId) {
        const preferred = list.find((c) => /sellgym marketing/i.test(c.name || '')) || list[0];
        setSelectedCampaignId(String(preferred.id));
      }
    } catch (e) {
      notify({ type: 'error', message: e.message || 'Could not load campaigns' });
    } finally {
      setLoadingCampaigns(false);
    }
  };

  const handleApplyToOutreachCampaign = async () => {
    if (!selectedCampaignId || applyingToCampaign) return;
    setApplyingToCampaign(true);
    try {
      const steps = applyMode === 'all8'
        ? ORDERED_SEQUENCE_TEMPLATE_IDS.map((item) => ({
            template_id: item.id,
            ...(item.id === selectedId ? { subject, fields } : {}),
            wait_days_after_previous: Number(stepWaits[item.id] ?? item.defaultWait) || 0,
          }))
        : [{
            template_id: selectedId,
            subject,
            fields,
            wait_days_after_previous: Number(singleWaitDays) || 0,
          }];

      const res = await api.post('/admin/marketing-templates/apply-sequence', {
        campaign_id: Number(selectedCampaignId),
        steps,
        replace_existing: replaceExisting,
      });
      notify({
        type: 'success',
        message: `Added ${res?.created_steps?.length || steps.length} step(s) to "${res?.campaign_name || 'campaign'}".`,
      });
      setShowCampaignModal(false);
      navigate(`/campaigns/${selectedCampaignId}#sequences`);
    } catch (e) {
      notify({ type: 'error', message: e.message || 'Failed to apply templates to campaign' });
    } finally {
      setApplyingToCampaign(false);
    }
  };

  const insertMergeTagIntoSubject = (tag) => {
    setSubject((prev) => (prev ? `${prev} ${tag}` : tag));
  };

  return (
    <div className="min-h-0 flex-1 overflow-y-auto bg-[#F4F7FA] p-6 lg:p-8 text-[#0F172A]">
      <div className="max-w-7xl mx-auto space-y-6">
        {/* Header */}
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div>
            <div className="flex items-center gap-2.5">
              <span className="inline-flex h-9 w-9 items-center justify-center rounded-xl bg-[#001B5E] text-[#7CFF00] shadow-sm">
                <RiSparkling2Line size={19} />
              </span>
              <div>
                <h1 className="text-2xl font-extrabold tracking-tight text-[#001B5E]">
                  Marketing Templates Studio
                </h1>
                <p className="text-xs sm:text-sm text-slate-600">
                  Internal admin-only HTML outreach templates for promoting sellGym. Never visible to customer accounts.
                </p>
              </div>
            </div>
          </div>

          <div className="inline-flex items-center gap-1.5 rounded-full bg-[#001B5E] px-3.5 py-1.5 text-[11px] font-bold text-[#7CFF00] shadow-sm">
            <RiShieldKeyholeLine size={14} />
            <span>INTERNAL ADMIN ONLY · ISOLATED</span>
          </div>
        </div>

        {loadError && (
          <div className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
            {loadError}
          </div>
        )}

        {/* A. Template Selector (3 Selectable Cards) */}
        <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
          {loading
            ? [1, 2, 3].map((n) => (
                <div key={n} className="h-56 rounded-2xl border border-slate-200 bg-white animate-pulse p-4" />
              ))
            : templates.map((tpl) => {
                const isSelected = tpl.id === selectedId;
                const thumbHtml = (defaultsPreview?.[tpl.id] || defaultsRendered?.[tpl.id])?.html || '';
                return (
                  <button
                    key={tpl.id}
                    type="button"
                    onClick={() => selectTemplate(tpl)}
                    data-template-card={tpl.id}
                    className={`text-left rounded-2xl border bg-white p-4 transition-all flex flex-col gap-3 shadow-sm hover:shadow-md ${
                      isSelected
                        ? 'border-2 border-[#001B5E] ring-2 ring-[#7CFF00]/70'
                        : 'border-slate-200 hover:border-slate-300'
                    }`}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div>
                        <span className="inline-block rounded-full bg-[#001B5E]/10 px-2.5 py-0.5 text-[10px] font-bold uppercase tracking-wider text-[#001B5E]">
                          {tpl.audience}
                        </span>
                        <h2 className="mt-1.5 text-sm font-extrabold text-[#001B5E]">{tpl.name}</h2>
                      </div>
                      {isSelected && (
                        <span className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-[#7CFF00] text-[#001B5E]">
                          <RiCheckLine size={15} />
                        </span>
                      )}
                    </div>
                    <p className="text-xs text-slate-600 line-clamp-2">{tpl.purpose}</p>
                    <div className="relative h-32 w-full overflow-hidden rounded-xl border border-slate-200 bg-[#F4F7FA] pointer-events-none flex justify-center">
                      {thumbHtml && (
                        <div className="relative w-[340px] h-full shrink-0 overflow-hidden">
                          <iframe
                            title={`${tpl.name} thumbnail`}
                            srcDoc={thumbHtml}
                            sandbox=""
                            className="origin-top-left border-0 bg-[#F4F7FA]"
                            style={{
                              width: '630px',
                              height: '520px',
                              transform: 'scale(0.54)',
                            }}
                          />
                        </div>
                      )}
                    </div>
                  </button>
                );
              })}
        </div>

        {/* C. Top Toolbar */}
        {activeTemplate && (
          <div className="rounded-2xl border border-slate-200 bg-white p-3.5 shadow-sm flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-2">
              {/* Desktop 600px vs Mobile 375px */}
              <div className="inline-flex rounded-xl border border-slate-200 bg-[#F4F7FA] p-1">
                <button
                  type="button"
                  onClick={() => setViewport('desktop')}
                  data-viewport-btn="desktop"
                  className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-bold transition-colors ${
                    viewport === 'desktop'
                      ? 'bg-[#001B5E] text-[#7CFF00]'
                      : 'text-slate-600 hover:text-[#001B5E]'
                  }`}
                >
                  <RiComputerLine size={14} /> Desktop 600px
                </button>
                <button
                  type="button"
                  onClick={() => setViewport('mobile')}
                  data-viewport-btn="mobile"
                  className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-bold transition-colors ${
                    viewport === 'mobile'
                      ? 'bg-[#001B5E] text-[#7CFF00]'
                      : 'text-slate-600 hover:text-[#001B5E]'
                  }`}
                >
                  <RiSmartphoneLine size={14} /> Mobile 375px
                </button>
              </div>

              {/* Merge-tag Preview Mode Toggle */}
              <button
                type="button"
                role="switch"
                aria-checked={sampleMode}
                onClick={() => setSampleMode((v) => !v)}
                data-sample-toggle
                className={`inline-flex items-center gap-2 rounded-xl border px-3 py-2 text-xs font-bold transition-colors ${
                  sampleMode
                    ? 'border-[#001B5E] bg-[#001B5E] text-white'
                    : 'border-slate-200 bg-white text-[#001B5E] hover:bg-slate-50'
                }`}
              >
                <RiEyeLine size={14} />
                <span>{sampleMode ? 'Preview: Sample Data' : 'Preview: Raw {{tags}}'}</span>
              </button>

              {sampleMode && (
                <div className="flex flex-wrap items-center gap-2 pl-1">
                  <input
                    type="text"
                    value={sampleName}
                    onChange={(e) => setSampleName(e.target.value)}
                    aria-label="Sample name"
                    placeholder="Alex"
                    className="w-28 rounded-lg border border-slate-300 px-2.5 py-1.5 text-xs focus:border-[#001B5E] focus:outline-none"
                  />
                  <input
                    type="text"
                    value={sampleCompany}
                    onChange={(e) => setSampleCompany(e.target.value)}
                    aria-label="Sample company"
                    placeholder="Apex Digital"
                    className="w-36 rounded-lg border border-slate-300 px-2.5 py-1.5 text-xs focus:border-[#001B5E] focus:outline-none"
                  />
                </div>
              )}
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={() => selectTemplate(activeTemplate)}
                className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50"
              >
                <RiRefreshLine size={14} /> Reset
              </button>
              <button
                type="button"
                onClick={handleCopySubject}
                data-copy-subject
                className="inline-flex items-center gap-1.5 rounded-xl border border-[#001B5E]/25 bg-white px-3.5 py-2 text-xs font-bold text-[#001B5E] hover:bg-slate-50"
              >
                {copiedKey === 'subject' ? <RiCheckLine size={14} className="text-emerald-600" /> : <RiFileCopyLine size={14} />}
                <span>{copiedKey === 'subject' ? 'Copied Subject!' : 'Copy Subject Line'}</span>
              </button>
              <button
                type="button"
                onClick={handleCopyHtml}
                data-copy-html
                className="inline-flex items-center gap-1.5 rounded-xl bg-[#001B5E] px-4 py-2 text-xs font-extrabold text-[#7CFF00] shadow-sm hover:bg-[#0B2F70]"
              >
                {copiedKey === 'html' ? <RiCheckLine size={14} /> : <RiCodeSSlashLine size={14} />}
                <span>{copiedKey === 'html' ? 'Copied HTML!' : 'Copy Ready-to-Send HTML'}</span>
              </button>
              <button
                type="button"
                onClick={openCampaignModal}
                data-apply-outreach-campaign
                className="inline-flex items-center gap-1.5 rounded-xl bg-[#7CFF00] px-3.5 py-2 text-xs font-extrabold text-[#001B5E] hover:bg-[#72e800]"
              >
                <RiSendPlaneLine size={14} />
                <span>Add to Outreach Campaign</span>
              </button>
              <button
                type="button"
                onClick={handleLoadIntoCampaign}
                data-load-campaign
                className="inline-flex items-center gap-1.5 rounded-xl border border-[#001B5E]/25 bg-white px-3.5 py-2 text-xs font-bold text-[#001B5E] hover:bg-slate-50"
              >
                <RiSendPlaneLine size={14} />
                <span>Test Email Blasts</span>
              </button>
            </div>
          </div>
        )}

        {/* Validation Banners */}
        {activeTemplate && (validation.errors?.length > 0 || validation.warnings?.length > 0) && (
          <div className="space-y-2">
            {validation.errors?.map((errMsg) => (
              <div key={errMsg} className="flex items-center gap-2 rounded-xl border border-red-200 bg-red-50 px-4 py-2.5 text-xs font-semibold text-red-700">
                <RiAlertLine size={16} className="shrink-0" />
                <span>{errMsg}</span>
              </div>
            ))}
            {validation.warnings?.map((warnMsg) => (
              <div key={warnMsg} className="flex items-center gap-2 rounded-xl border border-amber-200 bg-amber-50 px-4 py-2 text-xs font-medium text-amber-800">
                <RiAlertLine size={15} className="shrink-0" />
                <span>{warnMsg}</span>
              </div>
            ))}
          </div>
        )}

        {/* B. Editing and Sandboxed Preview Workspace */}
        {activeTemplate && (
          <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
            {/* Editable Subject & Content Fields */}
            <div className="lg:col-span-5 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm space-y-4">
              <div className="flex items-center justify-between border-b border-slate-100 pb-3">
                <div>
                  <h3 className="text-sm font-extrabold text-[#001B5E]">Edit Email Copy</h3>
                  <p className="text-[11px] text-slate-500">
                    Copy buttons always keep raw <code className="font-mono text-[#001B5E]">{'{{name}}'}</code> and <code className="font-mono text-[#001B5E]">{'{{companyname}}'}</code> intact.
                  </p>
                </div>
              </div>

              <div>
                <div className="flex items-center justify-between mb-1">
                  <label className="text-xs font-bold text-[#0F172A]">Subject Line</label>
                  <div className="flex items-center gap-1">
                    {MERGE_TAGS.map((tag) => (
                      <button
                        key={tag}
                        type="button"
                        onClick={() => insertMergeTagIntoSubject(tag)}
                        className="rounded-md bg-slate-100 px-1.5 py-0.5 text-[10px] font-mono font-bold text-[#001B5E] hover:bg-[#7CFF00]/40"
                      >
                        +{tag}
                      </button>
                    ))}
                  </div>
                </div>
                <input
                  type="text"
                  value={subject}
                  onChange={(e) => setSubject(e.target.value)}
                  className="w-full rounded-xl border border-slate-200 px-3 py-2 text-xs font-medium focus:border-[#001B5E] focus:outline-none"
                />
              </div>

              <div className="space-y-3 max-h-[640px] overflow-y-auto pr-1">
                {(activeTemplate.field_definitions || []).map((def) => (
                  <div key={def.key}>
                    <label className="block text-xs font-bold text-slate-700 mb-1">{def.label}</label>
                    {def.type === 'textarea' ? (
                      <textarea
                        rows={3}
                        value={fields[def.key] || ''}
                        onChange={(e) =>
                          setFields((prev) => ({
                            ...prev,
                            [def.key]: e.target.value,
                          }))
                        }
                        className="w-full rounded-xl border border-slate-200 px-3 py-2 text-xs leading-relaxed focus:border-[#001B5E] focus:outline-none"
                      />
                    ) : (
                      <input
                        type={def.type === 'url' ? 'url' : 'text'}
                        value={fields[def.key] || ''}
                        onChange={(e) =>
                          setFields((prev) => ({
                            ...prev,
                            [def.key]: e.target.value,
                          }))
                        }
                        className="w-full rounded-xl border border-slate-200 px-3 py-2 text-xs focus:border-[#001B5E] focus:outline-none"
                      />
                    )}
                  </div>
                ))}
              </div>
            </div>

            {/* Live Sandboxed Preview */}
            <div className="lg:col-span-7 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-3">
                <div className="min-w-0">
                  <div className="text-[11px] font-bold uppercase tracking-wider text-slate-500">
                    Subject Preview ({sampleMode ? 'Sample Mode' : 'Raw Tags'})
                  </div>
                  <div className="text-sm font-bold text-[#001B5E] truncate" data-preview-subject>
                    {previewSubject || subject}
                  </div>
                </div>
                <span className="rounded-full bg-slate-100 px-2.5 py-1 text-[11px] font-semibold text-slate-600">
                  {rendering ? 'Updating…' : viewport === 'desktop' ? '600px Desktop' : '375px Mobile'}
                </span>
              </div>

              <div className="rounded-2xl border border-slate-200 bg-[#F4F7FA] p-4 flex justify-center overflow-x-auto">
                <div
                  className="transition-all duration-200 bg-white rounded-xl shadow-md overflow-hidden border border-slate-200"
                  style={{ width: viewport === 'desktop' ? '600px' : '375px', maxWidth: '100%' }}
                >
                  <iframe
                    title="Admin Marketing Email Preview"
                    srcDoc={previewHtml}
                    sandbox=""
                    className="w-full border-0 block bg-[#F4F7FA]"
                    style={{ height: '720px' }}
                  />
                </div>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-500">
                <span>
                  CSS pulse/glow animations run progressively in supported clients (Apple Mail / WebKit); Gmail &amp; Outlook render the complete static fallback automatically.
                </span>
                <span className="font-mono font-semibold text-[#001B5E]">
                  {validation.merge_tags_found?.join(' · ') || 'No tags'}
                </span>
              </div>
            </div>
          </div>
        )}
      </div>

      {showCampaignModal && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4 backdrop-blur-sm"
          role="dialog"
          aria-modal="true"
          aria-label="Add Admin Templates to Outreach Campaign"
        >
          <div className="w-full max-w-lg rounded-2xl bg-white border border-slate-200 shadow-xl p-6 space-y-4">
            <div className="flex items-start justify-between gap-3">
              <div>
                <h2 className="text-lg font-extrabold text-[#001B5E]">Add Templates to Outreach Campaign</h2>
                <p className="text-xs text-slate-500 mt-0.5">
                  Directly add HTML sequence steps into an admin campaign (e.g., sellGym Marketing 1).
                </p>
              </div>
              <button
                type="button"
                onClick={() => setShowCampaignModal(false)}
                className="text-slate-400 hover:text-slate-700 text-lg leading-none"
              >
                ✕
              </button>
            </div>

            <div>
              <label className="block text-xs font-bold uppercase tracking-wider text-slate-500 mb-1.5">
                Target Campaign
              </label>
              {loadingCampaigns ? (
                <div className="text-xs text-slate-500 py-2">Loading campaigns…</div>
              ) : campaignsList.length === 0 ? (
                <div className="text-xs text-red-600 py-2">No campaigns found. Create one in Campaigns first.</div>
              ) : (
                <select
                  value={selectedCampaignId}
                  onChange={(e) => setSelectedCampaignId(e.target.value)}
                  className="w-full rounded-xl border border-slate-300 px-3 py-2 text-sm text-[#001B5E] font-semibold focus:border-[#001B5E] focus:outline-none"
                >
                  {campaignsList.map((c) => (
                    <option key={c.id} value={String(c.id)}>
                      {c.name} (#{c.id})
                    </option>
                  ))}
                </select>
              )}
            </div>

            <div className="grid grid-cols-2 gap-2">
              <button
                type="button"
                onClick={() => setApplyMode('all8')}
                className={`rounded-xl border p-3 text-left transition-all ${
                  applyMode === 'all8'
                    ? 'border-[#001B5E] bg-[#001B5E]/5 ring-1 ring-[#001B5E]'
                    : 'border-slate-200 hover:border-slate-300'
                }`}
              >
                <div className="text-xs font-extrabold text-[#001B5E]">All 8 Steps Sequence</div>
                <div className="text-[11px] text-slate-500 mt-0.5">Founder Q → Studio → Festivals → Invoices → Trust → Proof → Pricing → Trial</div>
              </button>
              <button
                type="button"
                onClick={() => setApplyMode('single')}
                className={`rounded-xl border p-3 text-left transition-all ${
                  applyMode === 'single'
                    ? 'border-[#001B5E] bg-[#001B5E]/5 ring-1 ring-[#001B5E]'
                    : 'border-slate-200 hover:border-slate-300'
                }`}
              >
                <div className="text-xs font-extrabold text-[#001B5E]">Current Template Only</div>
                <div className="text-[11px] text-slate-500 mt-0.5 truncate">{activeTemplate?.name || 'Selected'}</div>
              </button>
            </div>

            {applyMode === 'all8' ? (
              <div className="rounded-xl border border-slate-200 bg-slate-50 p-3 space-y-2 max-h-60 overflow-y-auto">
                {ORDERED_SEQUENCE_TEMPLATE_IDS.map((item, idx) => (
                  <div key={item.id} className="flex items-center justify-between gap-3 text-xs">
                    <span className="font-semibold text-[#001B5E] truncate">{item.label}</span>
                    <div className="flex items-center gap-1.5 shrink-0">
                      <span className="text-slate-500">{idx === 0 ? 'Start day' : 'Wait days'}</span>
                      <input
                        type="number"
                        min={0}
                        max={365}
                        disabled={idx === 0}
                        value={idx === 0 ? 0 : (stepWaits[item.id] ?? item.defaultWait)}
                        onChange={(e) =>
                          setStepWaits((prev) => ({ ...prev, [item.id]: Number(e.target.value) || 0 }))
                        }
                        className="w-16 rounded-lg border border-slate-300 px-2 py-1 text-xs font-semibold disabled:bg-slate-200"
                      />
                    </div>
                  </div>
                ))}
              </div>
            ) : (
              <div className="flex items-center justify-between rounded-xl border border-slate-200 bg-slate-50 p-3 text-xs">
                <span className="font-semibold text-[#001B5E]">Wait days after previous step</span>
                <input
                  type="number"
                  min={0}
                  max={365}
                  value={singleWaitDays}
                  onChange={(e) => setSingleWaitDays(Number(e.target.value) || 0)}
                  className="w-20 rounded-lg border border-slate-300 px-2 py-1 text-xs font-semibold"
                />
              </div>
            )}

            <label className="flex items-center gap-2 text-xs text-slate-600 cursor-pointer select-none">
              <input
                type="checkbox"
                checked={replaceExisting}
                onChange={(e) => setReplaceExisting(e.target.checked)}
              />
              <span>Replace existing sequence steps in this campaign (unchecked appends after existing steps)</span>
            </label>

            <div className="flex items-center justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setShowCampaignModal(false)}
                className="rounded-xl border border-slate-200 px-4 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={!selectedCampaignId || applyingToCampaign || campaignsList.length === 0}
                onClick={handleApplyToOutreachCampaign}
                className="rounded-xl bg-[#001B5E] px-4 py-2 text-xs font-extrabold text-[#7CFF00] hover:bg-[#0B2F70] disabled:opacity-50"
              >
                {applyingToCampaign ? 'Applying…' : 'Apply & Open Campaign'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
