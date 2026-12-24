import { useRef, useState } from 'react';
import ReactQuill from 'react-quill';
import 'react-quill/dist/quill.snow.css';
import {
  RiAddLine,
  RiArrowDownLine,
  RiArrowUpLine,
  RiCodeSSlashLine,
  RiDeleteBinLine,
  RiEditLine,
  RiImageLine,
  RiPaletteLine,
  RiText,
  RiUploadCloud2Line,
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
  { label: 'Editorial Serif (Georgia)', value: "Georgia, 'Times New Roman', serif" },
  { label: 'Clean Humanist (Trebuchet / Arial)', value: "'Trebuchet MS', Arial, sans-serif" },
];

/**
 * Rich, layout-aware visual + HTML customizer for all 10 SellGym Studio templates.
 * Supports typography, palette overrides, logo upload/positioning, image & GIF replacement/removal,
 * modular block reordering, independent dual columns, color-block styling, and frame borders.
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
  const [uploadingKey, setUploadingKey] = useState('');
  const [uploadError, setUploadError] = useState('');
  const [activeTarget, setActiveTarget] = useState('body'); // 'subject' | 'headline' | 'body'
  const [activeDualCol, setActiveDualCol] = useState('left_col'); // 'left_col' | 'right_col'
  const subjectRef = useRef(null);
  const headlineRef = useRef(null);
  const quillRef = useRef(null);
  const rawHtmlRef = useRef(null);
  const uploadInputRef = useRef(null);
  const pendingUploadCallback = useRef(null);

  const d = designJson || {};
  const layout = String(d.layout_key || '').toLowerCase();

  const setField = (key, val) => {
    onDesignChange?.({ ...d, [key]: val });
  };

  const setFields = (patch) => {
    onDesignChange?.({ ...d, ...patch });
  };

  const triggerUpload = (labelKey, onUrl) => {
    pendingUploadCallback.current = { labelKey, onUrl };
    uploadInputRef.current?.click();
  };

  const handleFileSelected = async (e) => {
    const file = e.target.files?.[0];
    const target = pendingUploadCallback.current;
    e.target.value = '';
    if (!file || !target) return;
    setUploadingKey(target.labelKey);
    setUploadError('');
    try {
      const res = await api.upload('/studio/assets', file);
      target.onUrl(res.url);
    } catch (err) {
      setUploadError(err?.message || 'Image upload failed');
    } finally {
      setUploadingKey('');
      pendingUploadCallback.current = null;
    }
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

  // Layout capability flags
  const supportsHeroMedia = ['split_visual', 'image_banner', 'color_blocks', 'creative_illustration', 'modern_saas', 'creative_illustrated', 'animated_motion', 'gradient_abstract', 'infographic_inspired', 'event_announcement'].includes(layout) || Boolean(d.hero_image);
  const supportsSecondarySection = ['brand_header', 'split_visual', 'image_banner', 'dual_column'].includes(layout);
  const supportsDivider = ['pure_minimal', 'brand_header', 'editorial', 'framed_message'].includes(layout);

  // Modular Cards helpers
  const modules = Array.isArray(d.modules) ? d.modules : [];
  const updateModule = (idx, patch) => {
    const next = modules.map((m, i) => (i === idx ? { ...m, ...patch } : m));
    setField('modules', next);
  };
  const moveModule = (idx, dir) => {
    const to = idx + dir;
    if (to < 0 || to >= modules.length) return;
    const next = [...modules];
    [next[idx], next[to]] = [next[to], next[idx]];
    setField('modules', next);
  };
  const removeModule = (idx) => {
    setField('modules', modules.filter((_, i) => i !== idx));
  };
  const addModule = (type) => {
    const next = [
      ...modules,
      {
        id: `mod_${Date.now()}`,
        type,
        heading: '[Section heading]',
        body_html: '<p>[Write your text]</p>',
        bg_color: '#f8fafc',
        padding: 20,
        image_url: type === 'image' ? '/api/studio/public/media/visual-module-card.png' : '',
        cta_label: type === 'cta' ? '[Button label]' : '',
        cta_url: type === 'cta' ? 'https://example.com' : '',
      },
    ];
    setField('modules', next);
  };

  // Dual Column helpers
  const dualColObj = (d[activeDualCol] && typeof d[activeDualCol] === 'object') ? d[activeDualCol] : {};
  const updateDualCol = (colKey, patch) => {
    setField(colKey, { ...(d[colKey] || {}), ...patch });
  };

  // Color Blocks helpers
  const colorBlocks = Array.isArray(d.blocks) && d.blocks.length ? d.blocks : [
    { color: '#1d4ed8', label: 'Block 1' },
    { color: '#eab308', label: 'Block 2' },
    { color: '#181c24', label: 'Block 3' },
    { color: '#d95f43', label: 'Block 4' },
  ];
  const updateColorBlock = (idx, colorVal) => {
    const next = colorBlocks.map((b, i) => (i === idx ? { ...b, color: colorVal } : b));
    setField('blocks', next);
  };

  const renderColorInput = (label, key, fallback) => (
    <div>
      <label className="block text-[11px] font-medium text-slate-600 mb-1">{label}</label>
      <div className="flex items-center gap-1.5 border border-slate-200 bg-white rounded-lg px-2 py-1">
        <input
          type="color"
          value={d[key] || fallback}
          onChange={(e) => setField(key, e.target.value)}
          className="w-5 h-5 rounded cursor-pointer border-0 p-0 shrink-0"
        />
        <span className="text-[11px] font-mono text-slate-600 truncate">{d[key] || fallback}</span>
      </div>
    </div>
  );

  return (
    <div className="space-y-4">
      <input
        ref={uploadInputRef}
        type="file"
        accept="image/png,image/jpeg,image/webp,image/gif"
        onChange={handleFileSelected}
        className="hidden"
      />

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
            placeholder="[Subject line]"
            className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm focus:border-[#0B2F70] focus:ring-2 focus:ring-[#0B2F70]/15"
          />
        </div>
        <div>
          <label className="block text-xs font-semibold text-slate-700 mb-1">Inbox Preview Preheader</label>
          <input
            type="text"
            value={previewText}
            onChange={(e) => onPreviewTextChange?.(e.target.value)}
            placeholder="[Preview text]"
            className="w-full rounded-xl border border-slate-200 px-3 py-2 text-sm focus:border-[#0B2F70] focus:ring-2 focus:ring-[#0B2F70]/15"
          />
        </div>
      </div>

      {/* Layout Styling & Content Controls */}
      {d.layout_key && (
        <div className="rounded-xl border border-slate-200 bg-slate-50/80 p-3.5 space-y-3.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-xs font-semibold text-[#062056] flex items-center gap-1.5">
              <RiPaletteLine size={15} className="text-emerald-600" />
              Design Structure &amp; Style ({String(d.layout_key).replace(/_/g, ' ')})
            </span>
            {uploadError && <span className="text-[11px] font-medium text-rose-600">{uploadError}</span>}
          </div>

          {/* Heading, Subheading & Footer */}
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
            <div>
              <label className="block text-[11px] font-medium text-slate-600 mb-1">Heading</label>
              <input
                ref={headlineRef}
                type="text"
                value={d.headline || ''}
                onFocus={() => setActiveTarget('headline')}
                onChange={(e) => setField('headline', e.target.value)}
                placeholder="[Heading]"
                className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs"
              />
            </div>
            <div>
              <div className="flex items-center justify-between mb-1">
                <label className="text-[11px] font-medium text-slate-600">Subheading</label>
                <label className="flex items-center gap-1 text-[10px] text-slate-500 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={d.show_subheadline !== false}
                    onChange={(e) => setField('show_subheadline', e.target.checked)}
                    className="rounded"
                  />
                  Show
                </label>
              </div>
              <input
                type="text"
                value={d.subheadline || ''}
                onChange={(e) => setField('subheadline', e.target.value)}
                placeholder="[Subheading]"
                className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs"
              />
            </div>
            <div>
              <label className="block text-[11px] font-medium text-slate-600 mb-1">Footer Note</label>
              <input
                type="text"
                value={d.footer_text || ''}
                onChange={(e) => setField('footer_text', e.target.value)}
                placeholder="[Footer note]"
                className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs"
              />
            </div>
          </div>

          {/* Palette, Fonts, Spacing & Alignment */}
          <div className="grid grid-cols-2 sm:grid-cols-6 gap-2.5 items-end">
            {renderColorInput('Primary', 'primary_color', '#111827')}
            {renderColorInput('Accent', 'accent_color', '#2563eb')}
            {renderColorInput('Outer Canvas', 'bg_color', '#f8fafc')}
            {renderColorInput('Card Surface', 'card_bg', '#ffffff')}
            {renderColorInput('Text Ink', 'text_color', '#1e293b')}
            <div>
              <label className="block text-[11px] font-medium text-slate-600 mb-1">Alignment</label>
              <select
                value={d.text_align || 'left'}
                onChange={(e) => setField('text_align', e.target.value)}
                className="w-full rounded-lg border border-slate-200 bg-white px-2 py-1.5 text-xs"
              >
                <option value="left">Left</option>
                <option value="center">Center</option>
                <option value="right">Right</option>
              </select>
            </div>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
            <div>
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
              <label className="block text-[11px] font-medium text-slate-600 mb-1">Body Typography</label>
              <select
                value={d.body_font || FONT_OPTIONS[0].value}
                onChange={(e) => setField('body_font', e.target.value)}
                className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs"
              >
                {FONT_OPTIONS.map((f) => (
                  <option key={f.value} value={f.value}>{f.label}</option>
                ))}
              </select>
            </div>
            <div>
              <label className="block text-[11px] font-medium text-slate-600 mb-1">Spacing / Density</label>
              <select
                value={d.spacing || 'comfortable'}
                onChange={(e) => setField('spacing', e.target.value)}
                className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs"
              >
                <option value="compact">Compact</option>
                <option value="comfortable">Comfortable</option>
                <option value="airy">Airy</option>
              </select>
            </div>
          </div>

          {/* Logo & Optional CTA Strip */}
          <div className="pt-2 border-t border-slate-200/80 grid grid-cols-1 lg:grid-cols-2 gap-3">
            {/* Logo Configuration */}
            <div className="rounded-lg border border-slate-200 bg-white p-2.5 space-y-2">
              <div className="flex items-center justify-between">
                <span className="text-[11px] font-semibold text-slate-700">Header Logo Block</span>
                <label className="flex items-center gap-1.5 text-[11px] text-slate-600 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={Boolean(d.show_logo)}
                    onChange={(e) => setField('show_logo', e.target.checked)}
                  />
                  Visible
                </label>
              </div>
              {d.show_logo && (
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                  <input
                    type="text"
                    value={d.logo_text || ''}
                    onChange={(e) => setField('logo_text', e.target.value)}
                    placeholder="[Logo]"
                    className="rounded-md border border-slate-200 px-2 py-1 text-xs"
                  />
                  <select
                    value={d.logo_position || 'left'}
                    onChange={(e) => setField('logo_position', e.target.value)}
                    className="rounded-md border border-slate-200 px-2 py-1 text-xs bg-white"
                  >
                    <option value="left">Logo Left</option>
                    <option value="center">Logo Center</option>
                    <option value="right">Logo Right</option>
                  </select>
                  <div className="flex gap-1">
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      disabled={uploadingKey === 'logo_url'}
                      onClick={() => triggerUpload('logo_url', (url) => setField('logo_url', url))}
                      className="flex-1 text-[11px]"
                    >
                      <RiUploadCloud2Line size={13} className="mr-1" />
                      {uploadingKey === 'logo_url' ? '...' : 'Upload'}
                    </Button>
                    {d.logo_url && (
                      <Button
                        type="button"
                        size="sm"
                        variant="ghost"
                        onClick={() => setField('logo_url', '')}
                        title="Remove uploaded logo image"
                      >
                        <RiDeleteBinLine size={13} />
                      </Button>
                    )}
                  </div>
                </div>
              )}
            </div>

            {/* CTA Configuration */}
            <div className="rounded-lg border border-slate-200 bg-white p-2.5 space-y-2">
              <div className="flex items-center justify-between">
                <span className="text-[11px] font-semibold text-slate-700">Call-To-Action Button</span>
                <label className="flex items-center gap-1.5 text-[11px] text-slate-600 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={d.show_cta !== false}
                    onChange={(e) => setField('show_cta', e.target.checked)}
                  />
                  Show CTA
                </label>
              </div>
              {d.show_cta !== false && (
                <div className="grid grid-cols-2 gap-2">
                  <input
                    type="text"
                    value={d.cta_label || ''}
                    onChange={(e) => setField('cta_label', e.target.value)}
                    placeholder="[Button label]"
                    className="rounded-md border border-slate-200 px-2 py-1 text-xs"
                  />
                  <input
                    type="text"
                    value={d.cta_url || ''}
                    onChange={(e) => setField('cta_url', e.target.value)}
                    placeholder="https://example.com"
                    className="rounded-md border border-slate-200 px-2 py-1 text-xs"
                  />
                </div>
              )}
            </div>
          </div>

          {/* Visual / Animated GIF / Banner Controls */}
          {supportsHeroMedia && (
            <div className="rounded-lg border border-slate-200 bg-white p-2.5 space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-[11px] font-semibold text-slate-700 flex items-center gap-1.5">
                  <RiImageLine size={14} className="text-slate-500" />
                  Visual Artwork / Motion Banner
                </span>
                <div className="flex items-center gap-3">
                  {d.animated_gif_url && (
                    <label className="flex items-center gap-1 text-[11px] text-slate-600 cursor-pointer">
                      <input
                        type="checkbox"
                        checked={Boolean(d.use_animated_gif)}
                        onChange={(e) => setField('use_animated_gif', e.target.checked)}
                      />
                      Animated GIF
                    </label>
                  )}
                  <label className="flex items-center gap-1 text-[11px] text-slate-600 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={d.show_hero_image !== false}
                      onChange={(e) => setField('show_hero_image', e.target.checked)}
                    />
                    Show Image
                  </label>
                </div>
              </div>
              {d.show_hero_image !== false && (
                <div className="grid grid-cols-1 sm:grid-cols-12 gap-2 items-center">
                  <input
                    type="text"
                    value={d.hero_image || ''}
                    onChange={(e) => setField('hero_image', e.target.value)}
                    placeholder="Image or GIF URL..."
                    className="sm:col-span-6 rounded-md border border-slate-200 px-2 py-1 text-xs"
                  />
                  {layout === 'image_banner' && (
                    <>
                      <select
                        value={d.banner_position || 'below_header'}
                        onChange={(e) => setField('banner_position', e.target.value)}
                        className="sm:col-span-2 rounded-md border border-slate-200 px-2 py-1 text-xs bg-white"
                      >
                        <option value="below_header">Below Logo</option>
                        <option value="top">Top Edge</option>
                      </select>
                      <input
                        type="number"
                        min={120}
                        max={360}
                        value={d.banner_height ?? 220}
                        onChange={(e) => setField('banner_height', Number(e.target.value) || 220)}
                        title="Banner Max Height (px)"
                        className="sm:col-span-1 rounded-md border border-slate-200 px-2 py-1 text-xs"
                      />
                    </>
                  )}
                  <div className={`${layout === 'image_banner' ? 'sm:col-span-3' : 'sm:col-span-6'} flex gap-1.5 justify-end`}>
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      disabled={uploadingKey === 'hero_image'}
                      onClick={() =>
                        triggerUpload('hero_image', (url) =>
                          setFields({ hero_image: url, use_animated_gif: false })
                        )
                      }
                      className="text-[11px]"
                    >
                      <RiUploadCloud2Line size={13} className="mr-1" />
                      {uploadingKey === 'hero_image' ? '...' : 'Replace'}
                    </Button>
                    {d.hero_image && (
                      <Button
                        type="button"
                        size="sm"
                        variant="ghost"
                        onClick={() => setFields({ hero_image: '', show_hero_image: false })}
                      >
                        Remove
                      </Button>
                    )}
                  </div>
                </div>
              )}
            </div>
          )}

          {/* Divider Controls (Pure Minimal, Brand Header, Editorial, Framed Message) */}
          {supportsDivider && (
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5 items-center bg-white rounded-lg border border-slate-200 p-2.5">
              <label className="flex items-center gap-2 text-[11px] font-semibold text-slate-700 cursor-pointer">
                <input
                  type="checkbox"
                  checked={layout === 'brand_header' ? d.show_footer_divider !== false : d.show_divider !== false}
                  onChange={(e) =>
                    setField(layout === 'brand_header' ? 'show_footer_divider' : 'show_divider', e.target.checked)
                  }
                />
                Show Horizontal Divider
              </label>
              {renderColorInput('Divider Color', 'divider_color', '#e5e7eb')}
              {layout !== 'brand_header' && (
                <div>
                  <label className="block text-[11px] font-medium text-slate-600 mb-1">Divider Thickness (px)</label>
                  <select
                    value={d.divider_thickness || 1}
                    onChange={(e) => setField('divider_thickness', Number(e.target.value))}
                    className="w-full rounded-md border border-slate-200 px-2 py-1 text-xs bg-white"
                  >
                    <option value={1}>1px Hairline</option>
                    <option value={2}>2px Medium</option>
                    <option value={3}>3px Bold</option>
                  </select>
                </div>
              )}
            </div>
          )}

          {/* Brand Header Specifics */}
          {layout === 'brand_header' && (
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5 bg-white rounded-lg border border-slate-200 p-2.5">
              <div>
                <label className="block text-[11px] font-medium text-slate-600 mb-1">Header Band Height</label>
                <select
                  value={d.header_height || 'medium'}
                  onChange={(e) => setField('header_height', e.target.value)}
                  className="w-full rounded-md border border-slate-200 px-2 py-1.5 text-xs bg-white"
                >
                  <option value="compact">Compact</option>
                  <option value="medium">Medium</option>
                  <option value="tall">Tall</option>
                </select>
              </div>
              <div>
                <div className="flex items-center justify-between mb-1">
                  <label className="text-[11px] font-medium text-slate-600">Header Text</label>
                  <input
                    type="checkbox"
                    checked={d.show_header_text !== false}
                    onChange={(e) => setField('show_header_text', e.target.checked)}
                  />
                </div>
                <input
                  type="text"
                  value={d.header_text || ''}
                  onChange={(e) => setField('header_text', e.target.value)}
                  placeholder="[Header text]"
                  className="w-full rounded-md border border-slate-200 px-2 py-1 text-xs"
                />
              </div>
              {renderColorInput('Header Text Ink', 'header_text_color', '#ffffff')}
            </div>
          )}

          {/* Editorial Specifics */}
          {layout === 'editorial' && (
            <div className="rounded-lg border border-slate-200 bg-white p-2.5 space-y-2.5">
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                <div>
                  <div className="flex items-center justify-between mb-1">
                    <label className="text-[11px] font-medium text-slate-600">Top Section Label</label>
                    <input
                      type="checkbox"
                      checked={d.show_header_label !== false}
                      onChange={(e) => setField('show_header_label', e.target.checked)}
                    />
                  </div>
                  <input
                    type="text"
                    value={d.header_label || ''}
                    onChange={(e) => setField('header_label', e.target.value)}
                    placeholder="[Section label]"
                    className="w-full rounded-md border border-slate-200 px-2 py-1 text-xs"
                  />
                </div>
                <div>
                  <div className="flex items-center justify-between mb-1">
                    <label className="text-[11px] font-medium text-slate-600">Pull-Quote Callout</label>
                    <input
                      type="checkbox"
                      checked={d.show_quote !== false}
                      onChange={(e) => setField('show_quote', e.target.checked)}
                    />
                  </div>
                  <input
                    type="text"
                    value={d.quote_callout || ''}
                    onChange={(e) => setField('quote_callout', e.target.value)}
                    placeholder="[Quote text]"
                    className="w-full rounded-md border border-slate-200 px-2 py-1 text-xs"
                  />
                </div>
              </div>
            </div>
          )}

          {/* Secondary Visual (Editorial / Creative Illustration) */}
          {['editorial', 'creative_illustration'].includes(layout) && (
            <div className="rounded-lg border border-slate-200 bg-white p-2.5 space-y-2">
              <div className="flex items-center justify-between">
                <span className="text-[11px] font-semibold text-slate-700">Optional Secondary Visual</span>
                <label className="flex items-center gap-1.5 text-[11px] text-slate-600 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={Boolean(d.show_secondary_image)}
                    onChange={(e) => setField('show_secondary_image', e.target.checked)}
                  />
                  Include Secondary Image
                </label>
              </div>
              {d.show_secondary_image && (
                <div className="flex gap-2 items-center">
                  <input
                    type="text"
                    value={d.secondary_image || ''}
                    onChange={(e) => setField('secondary_image', e.target.value)}
                    placeholder="Secondary image URL..."
                    className="flex-1 rounded-md border border-slate-200 px-2 py-1 text-xs"
                  />
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    disabled={uploadingKey === 'secondary_image'}
                    onClick={() => triggerUpload('secondary_image', (url) => setField('secondary_image', url))}
                  >
                    Upload
                  </Button>
                </div>
              )}
            </div>
          )}

          {/* Secondary Supporting Content (Brand Header, Split Visual, Image Banner, Dual Column) */}
          {supportsSecondarySection && (
            <div className="rounded-lg border border-slate-200 bg-white p-2.5 space-y-2">
              <div className="flex items-center justify-between">
                <span className="text-[11px] font-semibold text-slate-700">Optional Supporting Section Below</span>
                <label className="flex items-center gap-1.5 text-[11px] text-slate-600 cursor-pointer">
                  <input
                    type="checkbox"
                    checked={Boolean(d.show_secondary_section)}
                    onChange={(e) => setField('show_secondary_section', e.target.checked)}
                  />
                  Show Section
                </label>
              </div>
              {d.show_secondary_section && (
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                  <input
                    type="text"
                    value={d.secondary_heading || ''}
                    onChange={(e) => setField('secondary_heading', e.target.value)}
                    placeholder="[Section heading]"
                    className="rounded-md border border-slate-200 px-2 py-1 text-xs"
                  />
                  <input
                    type="text"
                    value={String(d.secondary_body_html || '').replace(/<[^>]+>/g, '')}
                    onChange={(e) => setField('secondary_body_html', `<p>${e.target.value}</p>`)}
                    placeholder="[Write your text]"
                    className="rounded-md border border-slate-200 px-2 py-1 text-xs"
                  />
                </div>
              )}
            </div>
          )}

          {/* Modular Cards Interactive Module Builder */}
          {layout === 'modular_cards' && (
            <div className="rounded-lg border border-slate-200 bg-white p-3 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <span className="text-xs font-semibold text-slate-800">Content Modules ({modules.length})</span>
                  <select
                    value={d.modules_layout || 'stack'}
                    onChange={(e) => setField('modules_layout', e.target.value)}
                    className="rounded-md border border-slate-200 px-2 py-1 text-[11px] bg-slate-50"
                  >
                    <option value="stack">1-Column Stack</option>
                    <option value="grid">2-Column Grid</option>
                  </select>
                </div>
                <div className="flex gap-1.5">
                  <Button type="button" size="sm" variant="outline" onClick={() => addModule('text')}>
                    <RiAddLine size={13} className="mr-1" /> Text Module
                  </Button>
                  <Button type="button" size="sm" variant="outline" onClick={() => addModule('image')}>
                    <RiAddLine size={13} className="mr-1" /> Image Module
                  </Button>
                </div>
              </div>

              <div className="space-y-2">
                {modules.map((mod, idx) => (
                  <div key={mod.id || idx} className="rounded-lg border border-slate-200 bg-slate-50 p-2.5 space-y-2">
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-[11px] font-bold text-slate-700">Module #{idx + 1}</span>
                      <div className="flex items-center gap-1">
                        <button type="button" onClick={() => moveModule(idx, -1)} className="p-1 text-slate-500 hover:text-slate-900" title="Move up"><RiArrowUpLine size={13} /></button>
                        <button type="button" onClick={() => moveModule(idx, 1)} className="p-1 text-slate-500 hover:text-slate-900" title="Move down"><RiArrowDownLine size={13} /></button>
                        <button type="button" onClick={() => removeModule(idx)} className="p-1 text-rose-500 hover:text-rose-700" title="Remove module"><RiDeleteBinLine size={13} /></button>
                      </div>
                    </div>
                    <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                      <input
                        type="text"
                        value={mod.heading || ''}
                        onChange={(e) => updateModule(idx, { heading: e.target.value })}
                        placeholder="[Section heading]"
                        className="rounded-md border border-slate-200 bg-white px-2 py-1 text-xs"
                      />
                      <div className="flex items-center gap-1.5 border border-slate-200 bg-white rounded-md px-2 py-1">
                        <input
                          type="color"
                          value={mod.bg_color || '#f8fafc'}
                          onChange={(e) => updateModule(idx, { bg_color: e.target.value })}
                          className="w-5 h-5 border-0 p-0 cursor-pointer"
                        />
                        <span className="text-[11px] text-slate-600">Card Bg</span>
                      </div>
                      <input
                        type="text"
                        value={mod.cta_label || ''}
                        onChange={(e) => updateModule(idx, { cta_label: e.target.value })}
                        placeholder="Optional CTA label"
                        className="rounded-md border border-slate-200 bg-white px-2 py-1 text-xs"
                      />
                    </div>
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
                      <input
                        type="text"
                        value={String(mod.body_html || '').replace(/<[^>]+>/g, '')}
                        onChange={(e) => updateModule(idx, { body_html: `<p>${e.target.value}</p>` })}
                        placeholder="[Write your text]"
                        className="rounded-md border border-slate-200 bg-white px-2 py-1 text-xs"
                      />
                      <div className="flex gap-1">
                        <input
                          type="text"
                          value={mod.image_url || ''}
                          onChange={(e) => updateModule(idx, { image_url: e.target.value })}
                          placeholder="Optional image URL..."
                          className="flex-1 rounded-md border border-slate-200 bg-white px-2 py-1 text-xs"
                        />
                        <Button
                          type="button"
                          size="sm"
                          variant="outline"
                          onClick={() => triggerUpload(`mod_img_${idx}`, (url) => updateModule(idx, { image_url: url }))}
                        >
                          Upload
                        </Button>
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* Dual Column Independent Editor */}
          {layout === 'dual_column' && (
            <div className="rounded-lg border border-slate-200 bg-white p-3 space-y-2.5">
              <div className="flex items-center justify-between">
                <span className="text-xs font-semibold text-slate-800">Symmetrical Two-Column Editor</span>
                <div className="inline-flex rounded-lg bg-slate-100 p-0.5 text-xs font-semibold">
                  <button
                    type="button"
                    onClick={() => setActiveDualCol('left_col')}
                    className={`px-2.5 py-1 rounded-md transition ${activeDualCol === 'left_col' ? 'bg-white text-slate-900 shadow-xs' : 'text-slate-600'}`}
                  >
                    Left Column
                  </button>
                  <button
                    type="button"
                    onClick={() => setActiveDualCol('right_col')}
                    className={`px-2.5 py-1 rounded-md transition ${activeDualCol === 'right_col' ? 'bg-white text-slate-900 shadow-xs' : 'text-slate-600'}`}
                  >
                    Right Column
                  </button>
                </div>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
                <input
                  type="text"
                  value={dualColObj.heading || ''}
                  onChange={(e) => updateDualCol(activeDualCol, { heading: e.target.value })}
                  placeholder="[Column heading]"
                  className="rounded-md border border-slate-200 px-2 py-1 text-xs"
                />
                <input
                  type="text"
                  value={String(dualColObj.body_html || '').replace(/<[^>]+>/g, '')}
                  onChange={(e) => updateDualCol(activeDualCol, { body_html: `<p>${e.target.value}</p>` })}
                  placeholder="[Write your text]"
                  className="rounded-md border border-slate-200 px-2 py-1 text-xs"
                />
                <select
                  value={dualColObj.text_align || 'left'}
                  onChange={(e) => updateDualCol(activeDualCol, { text_align: e.target.value })}
                  className="rounded-md border border-slate-200 px-2 py-1 text-xs bg-white"
                >
                  <option value="left">Align Left</option>
                  <option value="center">Align Center</option>
                </select>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-2 items-center">
                <div className="flex gap-1">
                  <input
                    type="text"
                    value={dualColObj.image_url || ''}
                    onChange={(e) => updateDualCol(activeDualCol, { image_url: e.target.value })}
                    placeholder="Column image URL..."
                    className="flex-1 min-w-0 rounded-md border border-slate-200 px-2 py-1 text-xs"
                  />
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    onClick={() => triggerUpload(activeDualCol, (url) => updateDualCol(activeDualCol, { image_url: url, show_image: true }))}
                  >
                    Upload
                  </Button>
                </div>
                <input
                  type="text"
                  value={dualColObj.cta_label || ''}
                  onChange={(e) => updateDualCol(activeDualCol, { cta_label: e.target.value, show_cta: Boolean(e.target.value) })}
                  placeholder="[Button label]"
                  className="rounded-md border border-slate-200 px-2 py-1 text-xs"
                />
                <input
                  type="text"
                  value={dualColObj.cta_url || ''}
                  onChange={(e) => updateDualCol(activeDualCol, { cta_url: e.target.value })}
                  placeholder="https://example.com"
                  className="rounded-md border border-slate-200 px-2 py-1 text-xs"
                />
              </div>
            </div>
          )}

          {/* Color Blocks Specifics */}
          {layout === 'color_blocks' && (
            <div className="rounded-lg border border-slate-200 bg-white p-3 space-y-2.5">
              <div className="grid grid-cols-2 sm:grid-cols-5 gap-2 items-end">
                <div>
                  <label className="block text-[11px] font-medium text-slate-600 mb-1">Block Arrangement</label>
                  <select
                    value={d.block_arrangement || 'asymmetric'}
                    onChange={(e) => setField('block_arrangement', e.target.value)}
                    className="w-full rounded-md border border-slate-200 px-2 py-1 text-xs bg-white"
                  >
                    <option value="asymmetric">Asymmetric Mosaic</option>
                    <option value="stacked">Stacked Bands</option>
                    <option value="framed_grid">4-Tile Grid</option>
                  </select>
                </div>
                {colorBlocks.slice(0, 4).map((blk, i) => (
                  <div key={i}>
                    <label className="block text-[11px] font-medium text-slate-600 mb-1">Block {i + 1}</label>
                    <div className="flex items-center gap-1.5 border border-slate-200 rounded-md px-2 py-1">
                      <input
                        type="color"
                        value={blk.color || '#1d4ed8'}
                        onChange={(e) => updateColorBlock(i, e.target.value)}
                        className="w-5 h-5 border-0 p-0 cursor-pointer"
                      />
                      <span className="text-[11px] font-mono text-slate-600">{blk.color}</span>
                    </div>
                  </div>
                ))}
              </div>
              <div className="pt-2 border-t border-slate-100 space-y-2">
                <div className="flex items-center justify-between">
                  <span className="text-[11px] font-semibold text-slate-700">Contrast Accent Section</span>
                  <input
                    type="checkbox"
                    checked={d.show_contrast_block !== false}
                    onChange={(e) => setField('show_contrast_block', e.target.checked)}
                  />
                </div>
                {d.show_contrast_block !== false && (
                  <div className="grid grid-cols-1 sm:grid-cols-4 gap-2 items-end">
                    {renderColorInput('Contrast Bg', 'contrast_bg', '#181c24')}
                    {renderColorInput('Contrast Ink', 'contrast_text_color', '#f9fafb')}
                    <input
                      type="text"
                      value={d.contrast_heading || ''}
                      onChange={(e) => setField('contrast_heading', e.target.value)}
                      placeholder="[Section heading]"
                      className="rounded-md border border-slate-200 px-2 py-1.5 text-xs"
                    />
                    <input
                      type="text"
                      value={String(d.contrast_body_html || '').replace(/<[^>]+>/g, '')}
                      onChange={(e) => setField('contrast_body_html', `<p>${e.target.value}</p>`)}
                      placeholder="[Write your text]"
                      className="rounded-md border border-slate-200 px-2 py-1.5 text-xs"
                    />
                  </div>
                )}
              </div>
            </div>
          )}

          {/* Framed Message Specifics */}
          {layout === 'framed_message' && (
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5 bg-white rounded-lg border border-slate-200 p-2.5">
              {renderColorInput('Frame Border Color', 'border_color', '#292524')}
              <div>
                <label className="block text-[11px] font-medium text-slate-600 mb-1">Border Thickness (px)</label>
                <select
                  value={d.border_width || 1}
                  onChange={(e) => setField('border_width', Number(e.target.value))}
                  className="w-full rounded-md border border-slate-200 px-2 py-1 text-xs bg-white"
                >
                  <option value={1}>1px Crisp</option>
                  <option value={2}>2px Classic</option>
                  <option value={3}>3px Strong</option>
                  <option value={4}>4px Bold</option>
                </select>
              </div>
              <div>
                <label className="block text-[11px] font-medium text-slate-600 mb-1">Inner Frame Padding (px)</label>
                <input
                  type="number"
                  min={20}
                  max={60}
                  value={d.inner_padding ?? 40}
                  onChange={(e) => setField('inner_padding', Number(e.target.value) || 40)}
                  className="w-full rounded-md border border-slate-200 px-2 py-1 text-xs"
                />
              </div>
            </div>
          )}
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
            placeholder="<p>[Write your text]</p>"
          />
        ) : (
          <div
            onFocus={() => setActiveTarget('body')}
            className="rounded-xl border border-slate-200 bg-white overflow-hidden [&_.ql-toolbar]:border-0 [&_.ql-toolbar]:border-b [&_.ql-toolbar]:border-slate-200 [&_.ql-toolbar]:bg-slate-50 [&_.ql-container]:border-0 [&_.ql-editor]:min-h-[180px] [&_.ql-editor]:text-sm"
          >
            <ReactQuill
              ref={quillRef}
              theme="snow"
              value={bodyHtml}
              onChange={(val) => onBodyHtmlChange?.(val)}
              modules={QUILL_MODULES}
              placeholder="Write your email content... Click any variable chip above to insert at your cursor."
            />
          </div>
        )}
      </div>
    </div>
  );
}
