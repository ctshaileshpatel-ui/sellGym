import { useEffect, useMemo, useState } from 'react';
import { createPortal } from 'react-dom';
import {
  RiComputerLine,
  RiSmartphoneLine,
  RiSunLine,
  RiMoonLine,
  RiSendPlane2Line,
  RiCloseLine,
  RiCheckLine,
  RiUser3Line,
  RiMailCheckLine,
} from 'react-icons/ri';
import { api } from '../../api';
import { Button } from '../ui/Button';

const DEFAULT_SAMPLE = {
  first_name: 'Sarah',
  last_name: 'Chen',
  company_name: 'Northstar Logistics',
  job_title: 'VP Revenue Operations',
  website: 'https://northstarlogistics.io',
  sender_name: 'Alex Rivera',
  email: 'sarah.chen@northstarlogistics.io',
};

function buildEmailSrcDoc(htmlContent, { darkMode = false, isHtml = true } = {}) {
  const origin = typeof window !== 'undefined' ? window.location.origin : '';
  const bg = darkMode ? '#0f172a' : '#f1f5f9';
  const fg = darkMode ? '#e2e8f0' : '#0f172a';
  const bodyInner = isHtml
    ? (htmlContent || '<p style="color:#64748b;padding:24px;">No email body content yet.</p>')
    : `<pre style="white-space:pre-wrap;font-family:-apple-system,Segoe UI,Arial,sans-serif;font-size:14px;line-height:1.65;margin:0;padding:20px;background:${darkMode ? '#1e293b' : '#ffffff'};color:${fg};border-radius:10px;">${String(htmlContent || '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')}</pre>`;

  return `<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8" />
${origin ? `<base href="${origin}/" />` : ''}
<meta name="viewport" content="width=device-width,initial-scale=1" />
<style>
  html, body {
    margin: 0;
    padding: 12px;
    background: ${bg};
    color: ${fg};
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Arial, sans-serif;
    overflow-x: hidden;
  }
  img { max-width: 100%; height: auto; }
  table { max-width: 100%; }
  a { word-break: break-word; }
  @media only screen and (max-width: 600px) {
    .sg-col {
      display: block !important;
      width: 100% !important;
      max-width: 100% !important;
      padding-left: 0 !important;
      padding-right: 0 !important;
      margin-bottom: 14px !important;
    }
    .sg-mobile-pad {
      padding: 20px 16px !important;
    }
  }
</style>
</head>
<body>${bodyInner}</body>
</html>`;
}

/**
 * Interactive Studio Preview + Live Personalization + Send Test Email Modal.
 * Rendered via Portal onto document.body so parent CSS transforms/scroll containers
 * never trap or misalign fixed viewport positioning.
 */
export default function StudioPreviewModal({
  open,
  onClose,
  title = 'Email Design Preview',
  subject = '',
  bodyHtml = '',
  isHtml = true,
  previewText = '',
  templateId = null,
  designJson = null,
  signatureMode = 'default',
  signatureId = null,
  signatureData = null,
  inboxes = [],
  defaultInboxId = null,
  campaignId = null,
  sequenceId = null,
  initialMode = 'combined', // 'combined' | 'template' | 'signature'
}) {
  const [viewMode, setViewMode] = useState(initialMode);
  const [viewport, setViewport] = useState('desktop'); // 'desktop' | 'mobile'
  const [darkAppearance, setDarkAppearance] = useState(false);
  const [sampleLead, setSampleLead] = useState(DEFAULT_SAMPLE);
  const [showSampleControls, setShowSampleControls] = useState(false);
  const [previewData, setPreviewData] = useState(null);
  const [loadingPreview, setLoadingPreview] = useState(false);

  const [inboxList, setInboxList] = useState(inboxes);
  const [selectedInboxId, setSelectedInboxId] = useState(defaultInboxId || (inboxes[0]?.id ?? ''));
  const [testEmail, setTestEmail] = useState('');
  const [sendingTest, setSendingTest] = useState(false);
  const [testResult, setTestResult] = useState(null);

  useEffect(() => {
    setViewMode(initialMode);
  }, [initialMode, open]);

  useEffect(() => {
    if (!open) return undefined;
    const onKey = (e) => {
      if (e.key === 'Escape') onClose?.();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  useEffect(() => {
    if (inboxes && inboxes.length > 0) {
      setInboxList(inboxes);
      if (!selectedInboxId) setSelectedInboxId(defaultInboxId || inboxes[0].id);
    } else if (open) {
      api.get('/inboxes').then((list) => {
        const arr = Array.isArray(list) ? list : (list?.items || []);
        setInboxList(arr);
        if (arr.length > 0 && !selectedInboxId) {
          setSelectedInboxId(defaultInboxId || arr[0].id);
        }
      }).catch(() => {});
    }
  }, [open, inboxes, defaultInboxId]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!open) return undefined;
    let active = true;
    const timer = setTimeout(async () => {
      setLoadingPreview(true);
      try {
        const effectiveSigMode =
          viewMode === 'template'
            ? 'none'
            : (viewMode === 'signature' && signatureMode === 'none' ? 'default' : signatureMode);

        if (campaignId && sequenceId) {
          const res = await api.post(`/campaigns/${campaignId}/preview`, {
            sequence_id: Number(sequenceId),
            inbox_id: selectedInboxId ? Number(selectedInboxId) : null,
            subject_override: subject,
            body_override: viewMode === 'signature' ? '<p style="margin:0;color:#64748b;font-size:13px;">Signature preview on sample outbound thread:</p>' : bodyHtml,
            is_html_override: isHtml,
            preview_text_override: previewText,
            template_id: viewMode === 'signature' ? null : templateId,
            template_snapshot_json: viewMode === 'signature' ? null : designJson,
            signature_mode: effectiveSigMode,
            signature_id: signatureId,
            signature_snapshot_json: signatureData,
            sample_overrides: sampleLead,
            use_sample: true,
          });
          if (active) {
            setPreviewData({
              subject: res.subject,
              html_body: res.body,
              text_body: res.text_body,
              is_html: res.is_html,
              has_signature: res.has_signature,
              signature_html: res.signature_html,
            });
          }
        } else {
          const res = await api.post('/studio/preview', {
            subject: viewMode === 'signature' ? 'Signature Preview' : subject,
            body_html: viewMode === 'signature' ? '' : bodyHtml,
            is_html: isHtml,
            preview_text: previewText,
            template_id: viewMode === 'signature' ? null : templateId,
            design_json: viewMode === 'signature' ? null : designJson,
            signature_mode: effectiveSigMode,
            signature_id: signatureId,
            signature_data: signatureData,
            inbox_id: selectedInboxId ? Number(selectedInboxId) : null,
            sample_overrides: sampleLead,
          });
          if (active) setPreviewData(res);
        }
      } catch (err) {
        if (active) {
          setPreviewData({
            subject: subject || '(Subject preview)',
            html_body: `<div style="padding:16px;color:#b91c1c;background:#fef2f2;border-radius:8px;">Preview error: ${err?.message || 'Unable to render preview'}</div>`,
            is_html: true,
          });
        }
      } finally {
        if (active) setLoadingPreview(false);
      }
    }, 120);

    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [
    open,
    viewMode,
    subject,
    bodyHtml,
    isHtml,
    previewText,
    templateId,
    designJson,
    signatureMode,
    signatureId,
    signatureData,
    selectedInboxId,
    sampleLead,
    campaignId,
    sequenceId,
  ]);

  const activeHtml = useMemo(() => {
    if (!previewData) return '';
    if (viewMode === 'signature' && previewData.signature_html) {
      return `<div style="max-width:560px;margin:16px auto;background:#ffffff;padding:24px;border-radius:12px;border:1px solid #e2e8f0;">${previewData.signature_html}</div>`;
    }
    return previewData.html_body || '';
  }, [previewData, viewMode]);

  const srcDoc = useMemo(
    () => buildEmailSrcDoc(activeHtml, { darkMode: darkAppearance, isHtml: previewData?.is_html ?? isHtml }),
    [activeHtml, darkAppearance, previewData?.is_html, isHtml]
  );

  const handleSendTest = async () => {
    const emailTrim = testEmail.trim();
    if (!emailTrim) return;
    setSendingTest(true);
    setTestResult(null);
    try {
      const effectiveSigMode =
        viewMode === 'template' ? 'none' : (signatureMode === 'none' && viewMode === 'signature' ? 'default' : signatureMode);
      if (campaignId && sequenceId) {
        const res = await api.post(`/campaigns/${campaignId}/send-test`, {
          sequence_id: Number(sequenceId),
          to_email: emailTrim,
          inbox_id: selectedInboxId ? Number(selectedInboxId) : null,
          subject_override: subject,
          body_override: bodyHtml,
          is_html_override: isHtml,
          preview_text_override: previewText,
        });
        setTestResult({ ok: true, msg: `Test sent via ${res.from_inbox || 'selected inbox'} (campaign analytics untouched)` });
      } else {
        const res = await api.post('/studio/send-test', {
          to_email: emailTrim,
          inbox_id: selectedInboxId ? Number(selectedInboxId) : null,
          subject,
          body_html: viewMode === 'signature' ? '<p>Signature live verification test email from SellGym Email Studio.</p>' : bodyHtml,
          is_html: isHtml,
          preview_text: previewText,
          template_id: viewMode === 'signature' ? null : templateId,
          design_json: viewMode === 'signature' ? null : designJson,
          signature_mode: effectiveSigMode,
          signature_id: signatureId,
          signature_data: signatureData,
          sample_overrides: sampleLead,
        });
        setTestResult({ ok: true, msg: `Test email dispatched via ${res.from_inbox} -> ${res.to_email}` });
      }
    } catch (err) {
      setTestResult({ ok: false, msg: err?.message || 'Failed to send test email' });
    } finally {
      setSendingTest(false);
    }
  };

  if (!open || typeof document === 'undefined') return null;

  return createPortal(
    <div
      role="dialog"
      aria-modal="true"
      aria-label={title}
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose?.();
      }}
      className="fixed inset-0 z-[9995] bg-slate-950/65 backdrop-blur-xs flex items-center justify-center p-2 sm:p-4 md:p-6"
    >
      <div className="bg-white rounded-2xl shadow-2xl border border-slate-200 w-full max-w-5xl h-[92dvh] sm:h-auto sm:max-h-[90dvh] flex flex-col overflow-hidden">
        {/* Header */}
        <div className="shrink-0 flex items-center justify-between gap-3 px-4 sm:px-5 py-3 bg-[#06183D] text-white">
          <div className="min-w-0 flex-1">
            <h3 className="text-sm sm:text-base font-semibold truncate">{title}</h3>
            <p className="text-[11px] sm:text-xs text-slate-300 truncate">
              Subject: <span className="text-white font-medium">{previewData?.subject || subject || '(No subject)'}</span>
            </p>
          </div>
          <div className="flex items-center gap-2 shrink-0">
            <button
              type="button"
              onClick={() => setShowSampleControls((v) => !v)}
              className={`px-2.5 py-1.5 rounded-lg text-xs font-medium border transition ${
                showSampleControls
                  ? 'bg-[#84F500] text-[#06183D] border-[#84F500]'
                  : 'bg-white/10 text-white border-white/20 hover:bg-white/15'
              }`}
            >
              <RiUser3Line className="inline mr-1" size={14} />
              <span className="hidden xs:inline">Sample Lead</span>
              <span className="xs:hidden">Lead</span>
            </button>
            <button
              type="button"
              onClick={onClose}
              aria-label="Close preview"
              className="p-1.5 rounded-lg text-slate-300 hover:text-white hover:bg-white/10"
            >
              <RiCloseLine size={20} />
            </button>
          </div>
        </div>

        {/* Controls Bar */}
        <div className="shrink-0 flex flex-wrap items-center justify-between gap-2 px-4 sm:px-5 py-2.5 bg-slate-50 border-b border-slate-200">
          <div className="flex items-center gap-1 bg-white border border-slate-200 rounded-lg p-0.5 overflow-x-auto max-w-full">
            {[
              { id: 'combined', label: 'Combined Email' },
              { id: 'template', label: 'Template Only' },
              { id: 'signature', label: 'Signature Only' },
            ].map((m) => (
              <button
                key={m.id}
                type="button"
                onClick={() => setViewMode(m.id)}
                className={`px-2.5 py-1 rounded-md text-xs font-medium transition whitespace-nowrap ${
                  viewMode === m.id
                    ? 'bg-[#062056] text-white'
                    : 'text-slate-600 hover:text-slate-900 hover:bg-slate-100'
                }`}
              >
                {m.label}
              </button>
            ))}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div className="flex items-center gap-1 bg-white border border-slate-200 rounded-lg p-0.5">
              <button
                type="button"
                onClick={() => setViewport('desktop')}
                className={`px-2.5 py-1 rounded-md text-xs font-medium flex items-center gap-1 whitespace-nowrap ${
                  viewport === 'desktop' ? 'bg-[#062056] text-white' : 'text-slate-600 hover:bg-slate-100'
                }`}
              >
                <RiComputerLine size={14} /> Desktop
              </button>
              <button
                type="button"
                onClick={() => setViewport('mobile')}
                className={`px-2.5 py-1 rounded-md text-xs font-medium flex items-center gap-1 whitespace-nowrap ${
                  viewport === 'mobile' ? 'bg-[#062056] text-white' : 'text-slate-600 hover:bg-slate-100'
                }`}
              >
                <RiSmartphoneLine size={14} /> Mobile 390px
              </button>
            </div>

            <button
              type="button"
              onClick={() => setDarkAppearance((v) => !v)}
              title="Toggle light/dark mail background check"
              className="px-2.5 py-1.5 rounded-lg border border-slate-200 bg-white text-xs font-medium text-slate-700 hover:bg-slate-100 flex items-center gap-1 whitespace-nowrap"
            >
              {darkAppearance ? <RiSunLine size={14} className="text-amber-500" /> : <RiMoonLine size={14} />}
              {darkAppearance ? 'Light View' : 'Dark View'}
            </button>
          </div>
        </div>

        {/* Sample Lead Personalization Drawer */}
        {showSampleControls && (
          <div className="shrink-0 px-4 sm:px-5 py-3 bg-emerald-50/70 border-b border-emerald-200/80 grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2 max-h-40 overflow-y-auto">
            {[
              ['first_name', 'First Name'],
              ['last_name', 'Last Name'],
              ['company_name', 'Company'],
              ['job_title', 'Job Title'],
              ['website', 'Website'],
              ['sender_name', 'Sender Name'],
            ].map(([k, lbl]) => (
              <div key={k}>
                <label className="block text-[10px] font-semibold uppercase tracking-wide text-slate-500 mb-0.5">{lbl}</label>
                <input
                  type="text"
                  value={sampleLead[k] || ''}
                  onChange={(e) => setSampleLead((prev) => ({ ...prev, [k]: e.target.value }))}
                  className="w-full rounded-lg border border-slate-200 bg-white px-2 py-1 text-xs text-slate-800"
                />
              </div>
            ))}
          </div>
        )}

        {/* Scrollable Email Iframe Canvas */}
        <div
          className={`flex-1 min-h-0 overflow-y-auto overflow-x-auto p-3 sm:p-5 flex justify-center items-start ${
            darkAppearance ? 'bg-slate-900' : 'bg-slate-100'
          }`}
        >
          <div
            className={`transition-all duration-200 bg-white rounded-xl shadow-lg border overflow-hidden shrink-0 ${
              viewport === 'mobile'
                ? 'w-full max-w-[390px] border-slate-300 ring-4 ring-slate-800/10'
                : 'w-full max-w-[720px] border-slate-200'
            }`}
          >
            {loadingPreview && (
              <div className="px-3 py-1 bg-[#062056]/5 text-[11px] text-[#062056] font-medium border-b border-slate-100">
                Rendering live preview...
              </div>
            )}
            <iframe
              title="SellGym Studio Email Preview"
              sandbox="allow-same-origin"
              srcDoc={srcDoc}
              className="w-full h-[55dvh] min-h-[360px] max-h-[640px] border-0 bg-transparent block"
            />
          </div>
        </div>

        {/* Send Test Email Footer */}
        <div className="shrink-0 px-4 sm:px-5 py-3 bg-white border-t border-slate-200 flex flex-col sm:flex-row sm:items-center justify-between gap-2.5">
          <div className="flex flex-wrap items-center gap-2 flex-1 min-w-0">
            <span className="text-xs font-semibold text-slate-700 flex items-center gap-1 whitespace-nowrap">
              <RiMailCheckLine size={15} className="text-emerald-600" />
              Send Test:
            </span>
            {inboxList.length > 0 && (
              <select
                value={selectedInboxId}
                onChange={(e) => setSelectedInboxId(e.target.value)}
                className="border border-slate-200 rounded-lg px-2 py-1.5 text-xs bg-slate-50 text-slate-700 max-w-full sm:max-w-[190px]"
              >
                {inboxList.map((ib) => (
                  <option key={ib.id} value={ib.id}>
                    From: {ib.email}
                  </option>
                ))}
              </select>
            )}
            <input
              type="email"
              value={testEmail}
              onChange={(e) => setTestEmail(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && handleSendTest()}
              placeholder="recipient@yourdomain.com"
              className="flex-1 min-w-[150px] border border-slate-200 rounded-lg px-3 py-1.5 text-xs focus:ring-2 focus:ring-emerald-500/30"
            />
            <Button
              size="sm"
              onClick={handleSendTest}
              disabled={sendingTest || !testEmail.trim() || !selectedInboxId}
            >
              <RiSendPlane2Line size={14} className="mr-1" />
              {sendingTest ? 'Sending...' : 'Send Test'}
            </Button>
          </div>

          <div className="flex items-center justify-between sm:justify-end gap-2 shrink-0">
            {testResult && (
              <span className={`text-xs font-medium flex items-center gap-1 truncate max-w-[260px] ${testResult.ok ? 'text-emerald-600' : 'text-rose-600'}`}>
                {testResult.ok && <RiCheckLine size={14} className="shrink-0" />}
                <span className="truncate">{testResult.msg}</span>
              </span>
            )}
            <Button size="sm" variant="outline" onClick={onClose}>
              Close
            </Button>
          </div>
        </div>
      </div>
    </div>,
    document.body
  );
}
