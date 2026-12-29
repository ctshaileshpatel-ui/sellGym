import { Link } from 'react-router-dom';
import {
  RiAddLine,
  RiCheckLine,
  RiGitBranchLine,
  RiMailSendLine,
  RiPaletteLine,
  RiShieldCheckLine,
  RiTimeLine,
  RiFlashlightLine,
  RiInboxLine,
  RiMoneyDollarCircleLine,
  RiGlobalLine,
} from 'react-icons/ri';

/**
 * Visual Workflow / Sequence Flow Canvas (clean dotted-grid builder).
 * Clicking any email step selects it directly in CampaignDetail's existing editor,
 * preserving 100% of save, A/B variant, preview, delete, and approval logic.
 */
export default function VisualSequenceFlow({
  sequences = [],
  campaign,
  selectedIdx,
  onSelectStep,
  onAddStep,
}) {
  const approved = String(campaign?.approval_status || '').toUpperCase() === 'APPROVED' && !campaign?.paused;

  return (
    <div className="rounded-3xl border border-slate-200 bg-white shadow-sm overflow-hidden mb-5">
      {/* Top bar matching reference visual workflow builder */}
      <div className="px-4 sm:px-6 py-3.5 border-b border-slate-200 bg-white flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5 min-w-0">
          <span className="w-8 h-8 rounded-xl bg-indigo-50 text-indigo-700 flex items-center justify-center shrink-0">
            <RiGitBranchLine size={18} />
          </span>
          <div className="min-w-0">
            <div className="text-sm font-extrabold text-[#062056] truncate">
              {campaign?.name || 'Campaign Sequence Flow'}
            </div>
            <div className="text-[11px] text-slate-500">
              {sequences.length} email step{sequences.length === 1 ? '' : 's'} · Click any step below to edit copy
            </div>
          </div>
        </div>
        <div className="flex items-center gap-2">
          <span
            className={`inline-flex items-center gap-1.5 px-3 py-1 rounded-full text-xs font-bold border ${
              approved
                ? 'bg-emerald-50 text-emerald-700 border-emerald-200'
                : 'bg-amber-50 text-amber-700 border-amber-200'
            }`}
          >
            <span className={`w-2 h-2 rounded-full ${approved ? 'bg-emerald-500' : 'bg-amber-500'}`} />
            {approved ? 'Active & Approved' : 'Paused / Needs Approval'}
          </span>
          <button
            type="button"
            onClick={onAddStep}
            className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl bg-[#062056] text-white text-xs font-bold hover:bg-[#0B2F70]"
          >
            <RiAddLine size={14} /> Add Step
          </button>
        </div>
      </div>

      {/* Dotted canvas + Right Shortcuts rail */}
      <div className="grid grid-cols-1 lg:grid-cols-12">
        {/* Dotted Grid Flow Canvas */}
        <div
          className="lg:col-span-9 p-6 sm:p-8 flex flex-col items-center overflow-x-auto"
          style={{
            backgroundColor: '#FAFBFD',
            backgroundImage: 'radial-gradient(#CBD5E1 1px, transparent 1px)',
            backgroundSize: '18px 18px',
          }}
        >
          {/* Trigger Node */}
          <div className="flex flex-col sm:flex-row items-center gap-3 w-full max-w-xl justify-center">
            <div className="w-full sm:w-64 rounded-2xl border-2 border-dashed border-indigo-300 bg-white px-4 py-3.5 shadow-sm">
              <div className="flex items-center gap-2 text-xs font-bold text-[#062056]">
                <span className="w-6 h-6 rounded-lg bg-indigo-100 text-indigo-700 flex items-center justify-center shrink-0">
                  <RiFlashlightLine size={13} />
                </span>
                Enters Campaign
              </div>
              <div className="text-[11px] text-slate-500 mt-1">
                From CRM Contacts, CSV, or Date Automation
              </div>
            </div>
            <Link
              to="/automations"
              className="w-full sm:w-52 rounded-2xl border-2 border-dashed border-slate-300 bg-white/80 hover:border-indigo-300 px-4 py-3.5 transition !no-underline"
            >
              <div className="flex items-center gap-2 text-xs font-bold text-slate-500">
                <RiGlobalLine size={14} /> Add Date / Country Rule
              </div>
              <div className="text-[11px] text-slate-400 mt-1">
                Festivals, payments &amp; renewals
              </div>
            </Link>
          </div>

          {/* Vertical connector */}
          <div className="w-0.5 h-6 bg-slate-300" />
          <div className="w-6 h-6 rounded-full border border-slate-300 bg-white text-slate-500 flex items-center justify-center text-xs shadow-sm">
            ↓
          </div>
          <div className="w-0.5 h-4 bg-slate-300" />

          {/* Sequence Step Nodes */}
          {sequences.length === 0 ? (
            <button
              type="button"
              onClick={onAddStep}
              className="w-full max-w-sm rounded-2xl border-2 border-dashed border-emerald-400 bg-emerald-50/70 hover:bg-emerald-50 px-5 py-6 text-center transition"
            >
              <RiAddLine className="mx-auto text-emerald-700 mb-1" size={22} />
              <div className="text-sm font-bold text-emerald-900">Create Your First Email Step</div>
              <div className="text-xs text-emerald-700 mt-0.5">
                Write copy or insert an animated branded template
              </div>
            </button>
          ) : (
            sequences.map((seq, idx) => {
              const isSelected = selectedIdx === idx;
              const waitDays = Number(seq.wait_days_after_previous || 0);
              return (
                <div key={seq.id ?? idx} className="flex flex-col items-center w-full max-w-xl">
                  {idx > 0 && (
                    <>
                      <div className="w-0.5 h-4 bg-slate-300" />
                      {/* Wait pill */}
                      <div className="rounded-xl border border-slate-200 bg-white px-3.5 py-1.5 shadow-sm flex items-center gap-1.5 text-[11px] font-bold text-slate-700">
                        <RiTimeLine className="text-amber-500" size={14} />
                        Wait {waitDays} day{waitDays === 1 ? '' : 's'}
                      </div>
                      <div className="w-0.5 h-3 bg-slate-300" />
                      {/* Branch pill matching Image 1 Yes / No */}
                      <div className="flex items-center gap-4 text-[10px] font-bold">
                        <span className="px-2 py-0.5 rounded-full bg-emerald-50 text-emerald-700 border border-emerald-200">
                          No Reply → Continue
                        </span>
                        <span className="px-2 py-0.5 rounded-full bg-rose-50 text-rose-700 border border-rose-200 inline-flex items-center gap-1">
                          <RiInboxLine size={11} /> Replied → Stop &amp; Unibox
                        </span>
                      </div>
                      <div className="w-0.5 h-4 bg-slate-300" />
                    </>
                  )}

                  <button
                    type="button"
                    onClick={() => onSelectStep?.(idx)}
                    className={`w-full max-w-sm text-left rounded-2xl border-2 px-4 py-3.5 bg-white shadow-sm transition ${
                      isSelected
                        ? 'border-indigo-500 ring-4 ring-indigo-500/10'
                        : 'border-dashed border-slate-300 hover:border-indigo-300'
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-2 text-xs font-bold text-[#062056]">
                        <span className="w-6 h-6 rounded-lg bg-sky-100 text-sky-700 flex items-center justify-center shrink-0">
                          <RiMailSendLine size={13} />
                        </span>
                        Step {idx + 1} · {seq.is_html ? 'Branded HTML' : 'Plain Email'}
                      </div>
                      {isSelected && (
                        <span className="text-[10px] font-bold px-2 py-0.5 rounded-full bg-indigo-100 text-indigo-700">
                          Editing
                        </span>
                      )}
                    </div>
                    <div className="text-xs text-slate-700 font-semibold mt-1.5 truncate">
                      {seq.subject || '(Same thread follow-up)'}
                    </div>
                    <div className="mt-2 flex items-center gap-2 text-[10px] text-emerald-700 font-semibold">
                      <RiShieldCheckLine size={12} /> Visible Unsubscribe footer auto-enforced
                    </div>
                  </button>
                </div>
              );
            })
          )}

          {sequences.length > 0 && (
            <>
              <div className="w-0.5 h-5 bg-slate-300" />
              <button
                type="button"
                onClick={onAddStep}
                className="w-8 h-8 rounded-full border-2 border-dashed border-slate-400 bg-white hover:border-[#062056] hover:text-[#062056] text-slate-500 flex items-center justify-center transition shadow-sm"
                title="Add follow-up step"
              >
                <RiAddLine size={16} />
              </button>
              <div className="w-0.5 h-4 bg-slate-300" />
              <div className="rounded-full bg-slate-100 border border-slate-200 px-3.5 py-1 text-[11px] font-semibold text-slate-500 inline-flex items-center gap-1.5">
                <RiCheckLine size={13} className="text-emerald-600" /> End Sequence
              </div>
            </>
          )}
        </div>

        {/* Right Shortcuts Sidebar matching Image 1 */}
        <aside className="lg:col-span-3 border-t lg:border-t-0 lg:border-l border-slate-200 bg-white p-4 space-y-2.5">
          <div className="text-xs font-extrabold uppercase tracking-wider text-slate-500 mb-1">
            Shortcuts
          </div>
          <button
            type="button"
            onClick={onAddStep}
            className="w-full flex items-center gap-2.5 px-3 py-2.5 rounded-xl border border-slate-200 bg-[#F8FAFC] hover:border-indigo-400 text-xs font-semibold text-slate-800 transition text-left"
          >
            <RiMailSendLine size={15} className="text-indigo-600 shrink-0" />
            Add Follow-Up Email
          </button>
          <Link
            to="/templates"
            className="w-full flex items-center gap-2.5 px-3 py-2.5 rounded-xl border border-slate-200 bg-[#F8FAFC] hover:border-emerald-400 text-xs font-semibold text-slate-800 transition !no-underline"
          >
            <RiPaletteLine size={15} className="text-emerald-600 shrink-0" />
            Animated Brand Templates
          </Link>
          <Link
            to="/automations"
            className="w-full flex items-center gap-2.5 px-3 py-2.5 rounded-xl border border-slate-200 bg-[#F8FAFC] hover:border-amber-400 text-xs font-semibold text-slate-800 transition !no-underline"
          >
            <RiMoneyDollarCircleLine size={15} className="text-amber-600 shrink-0" />
            Payment Follow-Up Rule
          </Link>
          <Link
            to="/automations"
            className="w-full flex items-center gap-2.5 px-3 py-2.5 rounded-xl border border-slate-200 bg-[#F8FAFC] hover:border-sky-400 text-xs font-semibold text-slate-800 transition !no-underline"
          >
            <RiGlobalLine size={15} className="text-sky-600 shrink-0" />
            Country Festival Greeting
          </Link>
          <div className="pt-2 border-t border-slate-100 text-[11px] text-slate-500 leading-relaxed">
            <strong className="text-slate-700">Safety built-in:</strong> every email automatically includes a visible unsubscribe link and respects stop-on-reply.
          </div>
        </aside>
      </div>
    </div>
  );
}
