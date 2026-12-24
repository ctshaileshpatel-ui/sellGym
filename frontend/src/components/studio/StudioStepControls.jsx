import { useState } from 'react';
import {
  RiEyeLine,
  RiLayoutMasonryLine,
  RiPaletteLine,
  RiQuillPenLine,
  RiSparklingLine,
} from 'react-icons/ri';
import EmailVisualEditor from './EmailVisualEditor';
import VariablePickerBar from './VariablePickerBar';
import { Button } from '../ui/Button';

/**
 * Reusable Template + Signature + Personalization Studio controls for Campaign Sequence steps.
 */
export default function StudioStepControls({
  step,
  onChange,
  templates = [],
  signatures = [],
  onOpenPreview = null,
}) {
  const [showVisualDesigner, setShowVisualDesigner] = useState(false);

  const selectedTemplate = templates.find((t) => Number(t.id) === Number(step.template_id));
  const designJson = step.template_snapshot_json || selectedTemplate?.design_json || null;
  const sigMode = step.signature_mode || 'default';

  const handleSelectTemplate = (val) => {
    if (!val) {
      onChange({
        template_id: null,
        template_snapshot_json: null,
      });
      setShowVisualDesigner(false);
      return;
    }
    const tpl = templates.find((t) => Number(t.id) === Number(val));
    if (!tpl) return;
    const dj = JSON.parse(JSON.stringify(tpl.design_json || {}));
    const patch = {
      template_id: tpl.id,
      template_snapshot_json: dj,
      is_html: true,
    };
    if (!String(step.subject || '').trim() && tpl.subject_default) {
      patch.subject = tpl.subject_default;
    }
    if (!String(step.preview_text || '').trim() && tpl.preview_text) {
      patch.preview_text = tpl.preview_text;
    }
    if (!String(step.body || '').trim() && dj.body_html) {
      patch.body = dj.body_html;
    }
    onChange(patch);
  };

  const handleLoadTemplateCopy = () => {
    if (!selectedTemplate) return;
    const dj = JSON.parse(JSON.stringify(selectedTemplate.design_json || {}));
    onChange({
      subject: selectedTemplate.subject_default || step.subject,
      preview_text: selectedTemplate.preview_text || step.preview_text,
      body: dj.body_html || step.body,
      template_snapshot_json: dj,
      is_html: true,
    });
  };

  const handleSelectSignatureMode = (val) => {
    if (val === 'none' || val === 'default') {
      onChange({
        signature_mode: val,
        signature_id: null,
        signature_snapshot_json: null,
      });
      return;
    }
    const sig = signatures.find((s) => Number(s.id) === Number(val));
    if (!sig) return;
    onChange({
      signature_mode: 'specific',
      signature_id: sig.id,
      signature_snapshot_json: {
        layout_key: sig.layout_key,
        fields_json: sig.fields_json || {},
        socials_json: sig.socials_json || {},
        style_json: sig.style_json || {},
      },
    });
  };

  const sigDropdownVal =
    sigMode === 'none'
      ? 'none'
      : sigMode === 'specific' && step.signature_id
      ? String(step.signature_id)
      : 'default';

  return (
    <div className="rounded-xl border border-slate-200 bg-slate-50/80 p-3.5 space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-1.5 text-xs font-bold text-[#062056]">
          <RiSparklingLine size={15} className="text-emerald-600" />
          <span>SellGym Design & Signature Studio</span>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          {designJson && (
            <Button
              type="button"
              size="sm"
              variant="outline"
              onClick={() => setShowVisualDesigner((v) => !v)}
            >
              <RiPaletteLine size={14} className="mr-1" />
              {showVisualDesigner ? 'Close Visual Studio' : 'Customize Design'}
            </Button>
          )}
          {onOpenPreview && (
            <Button type="button" size="sm" variant="outline" onClick={onOpenPreview}>
              <RiEyeLine size={14} className="mr-1" /> Desktop / Mobile Preview
            </Button>
          )}
        </div>
      </div>

      {/* Template + Signature Pair */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
        <div>
          <label className="block text-[11px] font-semibold text-slate-600 mb-1 flex items-center gap-1">
            <RiLayoutMasonryLine size={13} className="text-[#062056]" />
            Email Template Style
          </label>
          <select
            value={step.template_id ? String(step.template_id) : ''}
            onChange={(e) => handleSelectTemplate(e.target.value)}
            className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-2 text-xs text-slate-800"
          >
            <option value="">No Template (Blank / Plain Email)</option>
            {templates.map((t) => (
              <option key={t.id} value={t.id}>
                {t.name} ({t.category.replace(/_/g, ' ')})
              </option>
            ))}
          </select>
          {selectedTemplate && (
            <div className="mt-1 flex items-center justify-between text-[11px] text-slate-500">
              <span>Layout: {selectedTemplate.design_json?.layout_key?.replace(/_/g, ' ')}</span>
              <button
                type="button"
                onClick={handleLoadTemplateCopy}
                className="text-[#0B2F70] hover:underline font-medium"
              >
                Reset text to template sample
              </button>
            </div>
          )}
        </div>

        <div>
          <label className="block text-[11px] font-semibold text-slate-600 mb-1 flex items-center gap-1">
            <RiQuillPenLine size={13} className="text-emerald-600" />
            Email Signature
          </label>
          <select
            value={sigDropdownVal}
            onChange={(e) => handleSelectSignatureMode(e.target.value)}
            className="w-full rounded-lg border border-slate-200 bg-white px-2.5 py-2 text-xs text-slate-800"
          >
            <option value="default">Use Account / Inbox Default Signature</option>
            <option value="none">No Signature</option>
            {signatures.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name} ({s.layout_key.replace(/_/g, ' ')})
              </option>
            ))}
          </select>
          <p className="mt-1 text-[11px] text-slate-500">
            Placed automatically once at email end (never duplicated in follow-up quotes).
          </p>
        </div>
      </div>

      {/* Expandable Visual Template Studio (Colors, Hero, CTA, Typography) */}
      {showVisualDesigner && designJson && (
        <div className="pt-2 border-t border-slate-200 bg-white rounded-xl p-3.5">
          <EmailVisualEditor
            compact
            subject={step.subject || ''}
            onSubjectChange={(v) => onChange({ subject: v })}
            previewText={step.preview_text || ''}
            onPreviewTextChange={(v) => onChange({ preview_text: v })}
            designJson={designJson}
            onDesignChange={(dj) => onChange({ template_snapshot_json: dj, is_html: true })}
            bodyHtml={step.body || ''}
            onBodyHtmlChange={(bh) => onChange({ body: bh, is_html: true })}
          />
        </div>
      )}

      {/* Quick Variable Insert Bar when not expanded */}
      {!showVisualDesigner && (
        <VariablePickerBar
          compact
          onInsert={(tok) => onChange({ body: `${step.body || ''}${tok}` })}
        />
      )}
    </div>
  );
}
