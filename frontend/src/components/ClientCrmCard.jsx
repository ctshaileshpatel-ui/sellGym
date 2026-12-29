import { useCallback, useEffect, useState } from 'react';
import {
  RiSave3Line,
  RiAddLine,
  RiDeleteBinLine,
  RiPriceTag3Line,
  RiCalendarEventLine,
  RiChat3Line,
  RiCloseLine,
} from 'react-icons/ri';
import { api } from '../api';
import { Card } from './ui/Card';

const STAGE_OPTIONS = [
  { value: 'active', label: 'Active Client', cls: 'bg-emerald-100 text-emerald-800 border-emerald-200' },
  { value: 'renewal_due', label: 'Renewal Due', cls: 'bg-amber-100 text-amber-800 border-amber-200' },
  { value: 'follow_up', label: 'Follow-Up', cls: 'bg-sky-100 text-sky-800 border-sky-200' },
  { value: 'at_risk', label: 'At Risk', cls: 'bg-rose-100 text-rose-800 border-rose-200' },
  { value: 'past_client', label: 'Past Client', cls: 'bg-slate-200 text-slate-700 border-slate-300' },
  { value: 'prospect', label: 'Prospect', cls: 'bg-indigo-100 text-indigo-800 border-indigo-200' },
];

const PRESET_OPTIONS = [
  { value: 'general', label: 'General Service' },
  { value: 'agency', label: 'Digital / Service Agency' },
  { value: 'accounting', label: 'CA / Accounting / Legal' },
  { value: 'insurance_amc', label: 'Insurance / AMC / Service' },
  { value: 'clinic', label: 'Private Clinic (Non-Clinical)' },
];

const NOTE_TYPES = [
  { value: 'note', label: 'Note' },
  { value: 'call', label: 'Call' },
  { value: 'whatsapp', label: 'WhatsApp' },
  { value: 'meeting', label: 'Meeting' },
  { value: 'renewal', label: 'Renewal' },
  { value: 'document', label: 'Document' },
];

export function stageBadgeMeta(stage) {
  return STAGE_OPTIONS.find((s) => s.value === stage) || STAGE_OPTIONS[0];
}

export default function ClientCrmCard({ leadId }) {
  const [form, setForm] = useState(null);
  const [notes, setNotes] = useState([]);
  const [tagInput, setTagInput] = useState('');
  const [noteType, setNoteType] = useState('note');
  const [noteBody, setNoteBody] = useState('');
  const [saving, setSaving] = useState(false);
  const [addingNote, setAddingNote] = useState(false);
  const [message, setMessage] = useState(null);

  const load = useCallback(async () => {
    try {
      const res = await api.get(`/crm/clients/${leadId}`);
      const c = res?.client || {};
      setForm({
        name: c.name || '',
        company: c.company || '',
        phone: c.phone || '',
        client_stage: c.client_stage || 'active',
        industry_preset: c.industry_preset || 'general',
        deal_value: c.deal_value || '',
        tags: Array.isArray(c.tags) ? c.tags : [],
        birthday: c.birthday || '',
        anniversary: c.anniversary || '',
        renewal_date: c.renewal_date || '',
        next_followup_date: c.next_followup_date || '',
      });
      setNotes(res?.notes || []);
    } catch (err) {
      setMessage({ type: 'error', text: err?.message || 'Could not load CRM profile' });
    }
  }, [leadId]);

  useEffect(() => {
    if (leadId) load();
  }, [leadId, load]);

  const handleSave = async () => {
    if (!form) return;
    setSaving(true);
    setMessage(null);
    try {
      await api.patch(`/crm/clients/${leadId}`, form);
      setMessage({ type: 'success', text: 'Client profile saved.' });
      await load();
    } catch (err) {
      setMessage({ type: 'error', text: err?.message || 'Failed to save client profile' });
    } finally {
      setSaving(false);
    }
  };

  const handleAddTag = () => {
    const clean = tagInput.trim();
    if (!clean || !form) return;
    if (form.tags.some((t) => t.toLowerCase() === clean.toLowerCase())) {
      setTagInput('');
      return;
    }
    setForm({ ...form, tags: [...form.tags, clean] });
    setTagInput('');
  };

  const handleRemoveTag = (tag) => {
    setForm((prev) => ({
      ...prev,
      tags: prev.tags.filter((t) => t !== tag),
    }));
  };

  const handleAddNote = async (e) => {
    e.preventDefault();
    if (!noteBody.trim()) return;
    setAddingNote(true);
    setMessage(null);
    try {
      await api.post(`/crm/clients/${leadId}/notes`, {
        note_type: noteType,
        body: noteBody.trim(),
      });
      setNoteBody('');
      await load();
    } catch (err) {
      setMessage({ type: 'error', text: err?.message || 'Could not add note' });
    } finally {
      setAddingNote(false);
    }
  };

  const handleDeleteNote = async (noteId) => {
    try {
      await api.del(`/crm/clients/${leadId}/notes/${noteId}`);
      setNotes((prev) => prev.filter((n) => n.id !== noteId));
    } catch (err) {
      setMessage({ type: 'error', text: err?.message || 'Could not delete note' });
    }
  };

  if (!form) {
    return (
      <Card className="p-4 text-xs text-slate-500">Loading Smart Client CRM profile...</Card>
    );
  }

  const stageMeta = stageBadgeMeta(form.client_stage);

  return (
    <div className="space-y-5">
      <Card className="p-4 sm:p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 pb-3">
          <div className="flex flex-wrap items-center gap-2">
            <RiCalendarEventLine className="text-[#062056]" size={18} />
            <h2 className="text-base sm:text-lg font-semibold text-slate-900">Smart Client CRM Profile</h2>
            <span className={`px-2 py-0.5 rounded-full border text-[11px] font-semibold ${stageMeta.cls}`}>
              {stageMeta.label}
            </span>
          </div>
          <button
            type="button"
            onClick={handleSave}
            disabled={saving}
            className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg bg-[#062056] hover:bg-[#0B2F70] text-white text-xs sm:text-sm font-semibold disabled:opacity-60"
          >
            <RiSave3Line size={15} /> {saving ? 'Saving...' : 'Save CRM Profile'}
          </button>
        </div>

        {message && (
          <div
            className={`flex items-center justify-between px-3 py-2 rounded-lg text-xs border ${
              message.type === 'error'
                ? 'bg-rose-50 border-rose-200 text-rose-800'
                : 'bg-emerald-50 border-emerald-200 text-emerald-800'
            }`}
          >
            <span>{message.text}</span>
            <button type="button" onClick={() => setMessage(null)}><RiCloseLine size={14} /></button>
          </div>
        )}

        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3.5 text-xs">
          <div>
            <label className="block font-semibold text-slate-700 mb-1">Client Name</label>
            <input
              type="text"
              value={form.name}
              onChange={(e) => setForm({ ...form, name: e.target.value })}
              className="w-full px-3 py-2 rounded-lg border border-slate-300 text-sm"
            />
          </div>
          <div>
            <label className="block font-semibold text-slate-700 mb-1">Company / Organization</label>
            <input
              type="text"
              value={form.company}
              onChange={(e) => setForm({ ...form, company: e.target.value })}
              placeholder="e.g. Acme Studio"
              className="w-full px-3 py-2 rounded-lg border border-slate-300 text-sm"
            />
          </div>
          <div>
            <label className="block font-semibold text-slate-700 mb-1">Phone / WhatsApp</label>
            <input
              type="text"
              value={form.phone}
              onChange={(e) => setForm({ ...form, phone: e.target.value })}
              placeholder="+91 98765 43210"
              className="w-full px-3 py-2 rounded-lg border border-slate-300 text-sm"
            />
          </div>
          <div>
            <label className="block font-semibold text-slate-700 mb-1">Client Stage</label>
            <select
              value={form.client_stage}
              onChange={(e) => setForm({ ...form, client_stage: e.target.value })}
              className="w-full px-3 py-2 rounded-lg border border-slate-300 text-sm"
            >
              {STAGE_OPTIONS.map((o) => (
                <option key={o.value} value={o.value}>{o.label}</option>
              ))}
            </select>
          </div>
          <div>
            <label className="block font-semibold text-slate-700 mb-1">Business Preset</label>
            <select
              value={form.industry_preset}
              onChange={(e) => setForm({ ...form, industry_preset: e.target.value })}
              className="w-full px-3 py-2 rounded-lg border border-slate-300 text-sm"
            >
              {PRESET_OPTIONS.map((o) => (
                <option key={o.value} value={o.value}>{o.label}</option>
              ))}
            </select>
          </div>
          <div>
            <label className="block font-semibold text-slate-700 mb-1">Retainer / Policy / Deal Value</label>
            <input
              type="text"
              value={form.deal_value}
              onChange={(e) => setForm({ ...form, deal_value: e.target.value })}
              placeholder="e.g. $1,200/mo or ₹45,000/yr"
              className="w-full px-3 py-2 rounded-lg border border-slate-300 text-sm"
            />
          </div>
        </div>

        {/* Key Relationship Dates */}
        <div className="pt-3 border-t border-slate-100 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3.5 text-xs">
          <div>
            <label className="block font-semibold text-slate-700 mb-1">Renewal / Due Date</label>
            <input
              type="date"
              value={form.renewal_date}
              onChange={(e) => setForm({ ...form, renewal_date: e.target.value })}
              className="w-full px-3 py-2 rounded-lg border border-slate-300 text-sm"
            />
          </div>
          <div>
            <label className="block font-semibold text-slate-700 mb-1">Next Follow-Up Date</label>
            <input
              type="date"
              value={form.next_followup_date}
              onChange={(e) => setForm({ ...form, next_followup_date: e.target.value })}
              className="w-full px-3 py-2 rounded-lg border border-slate-300 text-sm"
            />
          </div>
          <div>
            <label className="block font-semibold text-slate-700 mb-1">Birthday (Annual)</label>
            <input
              type="date"
              value={form.birthday}
              onChange={(e) => setForm({ ...form, birthday: e.target.value })}
              className="w-full px-3 py-2 rounded-lg border border-slate-300 text-sm"
            />
          </div>
          <div>
            <label className="block font-semibold text-slate-700 mb-1">Anniversary / Start Date</label>
            <input
              type="date"
              value={form.anniversary}
              onChange={(e) => setForm({ ...form, anniversary: e.target.value })}
              className="w-full px-3 py-2 rounded-lg border border-slate-300 text-sm"
            />
          </div>
        </div>

        {/* Tags */}
        <div className="pt-3 border-t border-slate-100 space-y-2">
          <label className="flex items-center gap-1.5 text-xs font-semibold text-slate-700">
            <RiPriceTag3Line size={14} /> Tags (e.g. VIP, Retainer, GST, Diwali List)
          </label>
          <div className="flex flex-wrap gap-1.5">
            {form.tags.map((t) => (
              <span
                key={t}
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-slate-100 border border-slate-200 text-xs font-medium text-slate-700"
              >
                {t}
                <button type="button" onClick={() => handleRemoveTag(t)} className="hover:text-rose-600">
                  <RiCloseLine size={13} />
                </button>
              </span>
            ))}
          </div>
          <div className="flex gap-2 max-w-sm">
            <input
              type="text"
              value={tagInput}
              onChange={(e) => setTagInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault();
                  handleAddTag();
                }
              }}
              placeholder="Add tag..."
              className="flex-1 px-3 py-1.5 rounded-lg border border-slate-300 text-xs"
            />
            <button
              type="button"
              onClick={handleAddTag}
              className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg border border-slate-300 text-xs font-semibold text-slate-700 hover:bg-slate-50"
            >
              <RiAddLine size={14} /> Add
            </button>
          </div>
        </div>
      </Card>

      {/* Notes & Activity Timeline */}
      <Card className="p-4 sm:p-5 space-y-4">
        <div className="flex items-center gap-2 border-b border-slate-200 pb-2">
          <RiChat3Line className="text-[#062056]" size={18} />
          <h2 className="text-base sm:text-lg font-semibold text-slate-900">Notes &amp; Activity Log ({notes.length})</h2>
        </div>

        <form onSubmit={handleAddNote} className="flex flex-col sm:flex-row gap-2.5">
          <select
            value={noteType}
            onChange={(e) => setNoteType(e.target.value)}
            className="sm:w-36 px-3 py-2 rounded-lg border border-slate-300 text-xs font-medium"
          >
            {NOTE_TYPES.map((nt) => (
              <option key={nt.value} value={nt.value}>{nt.label}</option>
            ))}
          </select>
          <input
            type="text"
            value={noteBody}
            onChange={(e) => setNoteBody(e.target.value)}
            placeholder="Log a call, WhatsApp chat, document received, or renewal note..."
            className="flex-1 px-3 py-2 rounded-lg border border-slate-300 text-xs sm:text-sm"
          />
          <button
            type="submit"
            disabled={addingNote || !noteBody.trim()}
            className="inline-flex items-center justify-center gap-1 px-4 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white text-xs sm:text-sm font-semibold disabled:opacity-60 shrink-0"
          >
            <RiAddLine size={15} /> Log
          </button>
        </form>

        {notes.length === 0 ? (
          <p className="text-xs text-slate-500 py-2">No notes yet. Log calls, documents received, or client updates above.</p>
        ) : (
          <ul className="space-y-2.5">
            {notes.map((n) => (
              <li key={n.id} className="p-3 rounded-lg bg-slate-50 border border-slate-200 flex items-start justify-between gap-3">
                <div className="min-w-0 space-y-1">
                  <div className="flex flex-wrap items-center gap-2 text-[11px]">
                    <span className="px-2 py-0.5 rounded bg-white border border-slate-200 font-semibold uppercase text-slate-700">
                      {n.note_type}
                    </span>
                    <span className="text-slate-400">
                      {n.created_at ? new Date(n.created_at).toLocaleString() : ''}
                    </span>
                  </div>
                  <p className="text-xs sm:text-sm text-slate-800 whitespace-pre-wrap break-words">{n.body}</p>
                </div>
                <button
                  type="button"
                  onClick={() => handleDeleteNote(n.id)}
                  title="Delete note"
                  className="p-1 text-slate-400 hover:text-rose-600 shrink-0"
                >
                  <RiDeleteBinLine size={15} />
                </button>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </div>
  );
}
