import { useRef, useState } from 'react';
import ReactQuill from 'react-quill';
import 'react-quill/dist/quill.snow.css';
import {
  RiCodeSSlashLine,
  RiEditLine,
  RiUploadCloud2Line,
  RiPaletteLine,
  RiText,
} from 'react-icons/ri';
import { api } from '../../api';
import { Button } from '../ui/Button';
import VariablePickerBar from './VariablePickerBar';

const QUILL_MODULES = {
  toolbar: [
    [{ header: [1, 2, 3, false] }],
    ['bold', 'italic', 'underline', 'strike'],
    [{ list: 'ordered' }, { list: 'bullet' }],
    [{ align: [] }],
    ['link', 'clean'],
  ],
};

const FONT_OPTIONS = [
  { label: 'Modern Sans (Segoe UI / Arial)', value: "-apple-system, 'Segoe UI', Roboto, Arial, sans-serif" },
  { label: 'Executive Serif (Georgia)', value: "Georgia, 'Times New Roman', serif" },
  { label: 'Clean Editorial (Trebuchet / Arial)', value: "'Trebuchet MS', Arial, sans-serif" },
];

/**
 * Rich visual + optional HTML source customizer for any SellGym Email Template design_json.
 */
export default function EmailVisualEditor({
  subject = '',
  onSubjectChange,
  previewText = '',
  onPreviewTextChange,
  designJson = {},
  onDesignChange,
  bodyHtml = '',
  onBodyHtmlChange,
  compact = false,
}) {
  const [sourceMode, setSourceMode] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState('');
  const [activeTarget, setActiveTarget] = useState('body'); // 'subject' | 'headline' | 'body'
  const subjectRef = useRef(null);
  const headlineRef = useRef(null);
  const quillRef = useRef(null);
  const rawHtmlRef = useRef(null);
  const fileRef = useRef(null);

  const d = designJson || {};
  const setField = (key, val) => {
    onDesignChange?.({ ...d, [key]: val });
  };

  const insertToken = (token) => {
    if (activeTarget === 'subject' && subjectRef.current) {
      const el = subjectRef.current;
      const start = el.selectionStart ?? subject.length;
      const end = el.selectionEnd ?? subject.length;
      const next = subject.slice(0, start) + token + subject.slice(end);
      onSubjectChange?.(next);
      requestAnimationFrame(() => {
        el.focus();
        el.setSelectionRange(start + token.length, start + token.length);
      });
      return;
    }
    if (activeTarget === 'headline' && headlineRef.current) {
      const el = headlineRef.current;
      const cur = d.headline || '';
      const start = el.selectionStart ?? cur.length;
      const end = el.selectionEnd ?? cur.length;
      const next = cur.slice(0, start) + token + cur.slice(end);
      setField('headline', next);
      requestAnimationFrame(() => {
        el.focus();
        el.setSelectionRange(start + token.length, start + token.length);
      });
      return;
    }
    if (sourceMode && rawHtmlRef.current) {
      const el = rawHtmlRef.current;
      const start = el.selectionStart ?? bodyHtml.length;
      const end = el.selectionEnd ?? bodyHtml.length;
      const next = bodyHtml.slice(0, start) + token + bodyHtml.slice(end);
      onBodyHtmlChange?.(next);
      requestAnimationFrame(() => {
        el.focus();
        el.setSelectionRange(start + token.length, start + token.length);
      });
      return;
    }
    if (quillRef.current) {
      const editor = quillRef.current.getEditor();
      const range = editor.getSelection(true);
      const pos = range ? range.index : editor.getLength() - 1;
      editor.insertText(pos, token, 'user');
      editor.setSelection(pos + token.length, 0);
      return;
    }
    onBodyHtmlChange?.(`${bodyHtml || ''}${token}`);
  };

  const handleHeroUpload = async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setUploading(true);
    setUploadError('');
    try {
      const res = await api.upload('/studio/assets', file);
      setField('hero_image', res.url);
    } catch (err) {
      setUploadError(err?.message || 'Image upload failed');
    } finally {
      setUploading(false);
      e.target.value = '';
    }
  };

  return (
    <div className="space-y-4">
      <VariablePickerBar onInsert={insertToken} compact={compact} />

      {/* Subject & Preheader */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
        <div>
          <label className="block text-xs font-semibold text-slate-700 mb-1">Email Subject Line</label>
          <input
            ref={subjectRef}
            type="text"
            value={subject}
            onFocus={() => setActiveTarget('subject')}
            onChange={(e) => onSubjectChange?.(e.target.value)}
            placeholder="Quick idea for {{company_name}}, {{first_name}}"
            className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm focus:border-[#0B2F70] focus:ring-2 focus:ring-[#0B2F70]/15"
          />
        </div>
        <div>
          <label className="block text-xs font-semibold text-slate-700 mb-1">Inbox Preview Preheader</label>
          <input
            type="text"
            value={previewText}
            onChange={(e) => onPreviewTextChange?.(e.target.value)}
            placeholder="Shown next to the subject line in Gmail & Outlook..."
            className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm focus:border-[#0B2F70] focus:ring-2 focus:ring-[#0B2F70]/15"
          />
        </div>
      </div>

      {/* Template Header & Copy Controls */}
      {d.layout_key && (
        <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5 space-y-3">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-[#062056] flex items-center gap-1.5">
              <RiPaletteLine size={15} className="text-emerald-600" />
              Visual Layout Controls ({String(d.layout_key).replace(/_/g, ' ')})
            </span>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            <div>
              <label className="block text-[11px] font-medium text-slate-600 mb-1">Headline</label>
              <input
                ref={headlineRef}
                type="text"
                value={d.headline || ''}
                onFocus={() => setActiveTarget('headline')}
                onChange={(e) => setField('headline', e.target.value)}
                placeholder="Template headline..."
                className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs"
              />
            </div>
            <div>
              <label className="block text-[11px] font-medium text-slate-600 mb-1">Subheadline</label>
              <input
                type="text"
                value={d.subheadline || ''}
                onChange={(e) => setField('subheadline', e.target.value)}
                placeholder="Supporting context..."
                className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs"
              />
            </div>
            <div>
              <label className="block text-[11px] font-medium text-slate-600 mb-1">Kicker Badge</label>
              <input
                type="text"
                value={d.kicker || ''}
                onChange={(e) => setField('kicker', e.target.value)}
                placeholder="E.G. EXECUTIVE BRIEFING"
                className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs"
              />
            </div>
          </div>

          {/* Colors, Font & Spacing */}
          <div className="grid grid-cols-2 sm:grid-cols-5 gap-2.5 items-end">
            <div>
              <label className="block text-[11px] font-medium text-slate-600 mb-1">Primary Color</label>
              <div className="flex items-center gap-1.5 border border-slate-200 bg-white rounded-lg px-2 py-1">
                <input
                  type="color"
                  value={d.primary_color || '#062056'}
                  onChange={(e) => setField('primary_color', e.target.value)}
                  className="w-6 h-6 rounded cursor-pointer border-0 p-0"
                />
                <span className="text-[11px] font-mono text-slate-600">{d.primary_color || '#062056'}</span>
              </div>
            </div>
            <div>
              <label className="block text-[11px] font-medium text-slate-600 mb-1">Accent Color</label>
              <div className="flex items-center gap-1.5 border border-slate-200 bg-white rounded-lg px-2 py-1">
                <input
                  type="color"
                  value={d.accent_color || '#84f500'}
                  onChange={(e) => setField('accent_color', e.target.value)}
                  className="w-6 h-6 rounded cursor-pointer border-0 p-0"
                />
                <span className="text-[11px] font-mono text-slate-600">{d.accent_color || '#84f500'}</span>
              </div>
            </div>
            <div className="col-span-2">
              <label className="block text-[11px] font-medium text-slate-600 mb-1">Heading Typography</label>
              <select
                value={d.font_family || FONT_OPTIONS[0].value}
                onChange={(e) => setField('font_family', e.target.value)}
                className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs"
              >
                {FONT_OPTIONS.map((f) => (
                  <option key={f.value} value={f.value}>{f.label}</option>
                ))}
              </select>
            </div>
            <div>
              <label className="block text-[11px] font-medium text-slate-600 mb-1">Card Padding</label>
              <select
                value={d.spacing || 'comfortable'}
                onChange={(e) => setField('spacing', e.target.value)}
                className="w-full rounded-lg border border-slate-200 bg-white px-2 py-1.5 text-xs"
              >
                <option value="compact">Compact</option>
                <option value="comfortable">Comfortable</option>
                <option value="airy">Airy</option>
              </select>
            </div>
          </div>

          {/* CTA & Hero Media Controls */}
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5 items-center pt-1">
            <div>
              <label className="block text-[11px] font-medium text-slate-600 mb-1">CTA Button Label</label>
              <input
                type="text"
                value={d.cta_label || ''}
                onChange={(e) => setField('cta_label', e.target.value)}
                placeholder="Book a 15-min Intro"
                className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs"
              />
            </div>
            <div>
              <label className="block text-[11px] font-medium text-slate-600 mb-1">CTA Link URL</label>
              <input
                type="text"
                value={d.cta_url || ''}
                onChange={(e) => setField('cta_url', e.target.value)}
                placeholder="https://www.sellgym.in"
                className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs"
              />
            </div>
            <div>
              <label className="block text-[11px] font-medium text-slate-600 mb-1">Header Banner / GIF URL</label>
              <div className="flex gap-1.5">
                <input
                  type="text"
                  value={d.hero_image || ''}
                  onChange={(e) => setField('hero_image', e.target.value)}
                  placeholder="/api/studio/public/..."
                  className="flex-1 min-w-0 rounded-lg border border-slate-200 bg-white px-2 py-1.5 text-xs"
                />
                <input
                  ref={fileRef}
                  type="file"
                  accept="image/png,image/jpeg,image/webp,image/gif"
                  onChange={handleHeroUpload}
                  className="hidden"
                />
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  disabled={uploading}
                  onClick={() => fileRef.current?.click()}
                >
                  <RiUploadCloud2Line size={14} className="mr-1" />
                  {uploading ? '...' : 'Upload'}
                </Button>
              </div>
              {uploadError && <p className="text-[11px] text-rose-600 mt-1">{uploadError}</p>}
            </div>
          </div>
        </div>
      )}

      {/* Body Editor: Rich Text vs Sanitized HTML Source */}
      <div>
        <div className="flex items-center justify-between mb-1.5">
          <label className="text-xs font-semibold text-slate-700 flex items-center gap-1.5">
            <RiText size={14} className="text-slate-500" />
            Email Body Content
          </label>
          <button
            type="button"
            onClick={() => setSourceMode((v) => !v)}
            className="text-xs font-medium text-[#0B2F70] hover:underline flex items-center gap-1"
          >
            {sourceMode ? (
              <>
                <RiEditLine size={13} /> Visual Rich-Text Mode
              </>
            ) : (
              <>
                <RiCodeSSlashLine size={13} /> Advanced HTML Source
              </>
            )}
          </button>
        </div>

        {sourceMode ? (
          <textarea
            ref={rawHtmlRef}
            rows={10}
            value={bodyHtml}
            onFocus={() => setActiveTarget('body')}
            onChange={(e) => onBodyHtmlChange?.(e.target.value)}
            className="w-full rounded-xl border border-slate-300 bg-slate-950 text-emerald-300 font-mono text-xs p-3 leading-relaxed"
            placeholder="<p>Hi {{first_name}}, ...</p>"
          />
        ) : (
          <div
            onFocus={() => setActiveTarget('body')}
            className="rounded-xl border border-slate-200 bg-white overflow-hidden [&_.ql-toolbar]:border-0 [&_.ql-toolbar]:border-b [&_.ql-toolbar]:border-slate-200 [&_.ql-toolbar]:bg-slate-50 [&_.ql-container]:border-0 [&_.ql-editor]:min-h-[190px] [&_.ql-editor]:text-sm"
          >
            <ReactQuill
              ref={quillRef}
              theme="snow"
              value={bodyHtml}
              onChange={(val) => onBodyHtmlChange?.(val)}
              modules={QUILL_MODULES}
              placeholder="Write your personalized message... Click any variable chip above to insert at your cursor."
            />
          </div>
        )}
      </div>
    </div>
  );
}
