import { Link } from 'react-router-dom';
import {
  RiAddLine,
  RiCheckLine,
  RiDeleteBinLine,
  RiEditLine,
  RiEyeLine,
  RiFlashlightLine,
  RiGitBranchLine,
  RiGlobalLine,
  RiInboxLine,
  RiMailSendLine,
  RiMoneyDollarCircleLine,
  RiPaletteLine,
  RiShieldCheckLine,
  RiTimeLine,
} from 'react-icons/ri';

/**
 * Interactive Visual Sequence Flow Canvas (sole default view — zero scrolling).
 * Full CRUD directly from the flow:
 *  - Create: + Add Step (header, Shortcuts rail, bottom +, or empty canvas)
 *  - Read/Preview: click card (opens slide-over editor) or Eye icon (live preview)
 *  - Update: Pencil icon (opens slide-over editor directly in Edit mode)
 *  - Delete: Trash icon (with confirmation)
 */
export default function VisualSequenceFlow({
  sequences = [],
  campaign,
  selectedIdx,
  onSelectStep,
  onEditStep,
  onPreviewStep,
  onDeleteStep,
  onAddStep,
}) {
  const approved = String(campaign?.approval_status || '').toUpperCase() === 'APPROVED' && !campaign?.paused;

  return (
    <div className="rounded-3xl border border-slate-200 bg-white shadow-sm overflow-hidden">
      {/* Header bar */}
      <div className="px-4 sm:px-6 py-3.5 border-b border-slate-200 bg-white flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5 min-w-0">
          <span className="w-9 h-9 rounded-xl bg-[#062056]/5 text-[#062056] flex items-center justify-center shrink-0">
            <RiGitBranchLine size={18} />
          </span>
          <div className="min-w-0">
            <div className="text-sm sm:text-base font-extrabold text-[#062056] truncate">
              {campaign?.name || 'Campaign Sequence Flow'}
            </div>
            <div className="text-[11px] text-slate-500">
              {sequences.length} email step{sequences.length === 1 ? '' : 's'} · Click any step to view, edit, preview, or delete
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
            className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-[#062056] text-white text-xs font-bold hover:bg-[#0B2F70] transition shadow-sm"
          >
            <RiAddLine size={15} className="text-[#84F500]" /> Add Step
          </button>
        </div>
      </div>

      {/* Dotted canvas + Right Shortcuts rail */}
      <div className="grid grid-cols-1 lg:grid-cols-12">
        {/* Dotted Grid Flow Canvas */}
        <div
          className="lg:col-span-9 p-5 sm:p-8 flex flex-col items-center overflow-x-auto min-h-[540px]"
          style={{
            backgroundColor: '#FAFBFD',
            backgroundImage: 'radial-gradient(#CBD5E1 1px, transparent 1px)',
            backgroundSize: '18px 18px',
          }}
        >
          {/* Trigger Nodes */}
          <div className="flex flex-col sm:flex-row items-stretch gap-3 w-full max-w-2xl justify-center">
            <div className="flex-1 rounded-2xl border-2 border-dashed border-indigo-300 bg-white px-4 py-3.5 shadow-sm">
              <div className="flex items-center gap-2 text-xs font-bold text-[#062056]">
                <span className="w-6 h-6 rounded-lg bg-indigo-100 text-indigo-700 flex items-center justify-center shrink-0">
                  <RiFlashlightLine size={13} />
                </span>
                Enters Campaign
              </div>
              <div className="text-[11px] text-slate-500 mt-1">
                From Contacts &amp; Leads, CSV upload, or Date Automation
              </div>
            </div>
            <Link
              to="/automations"
              className="sm:w-56 rounded-2xl border-2 border-dashed border-slate-300 bg-white/90 hover:border-indigo-400 px-4 py-3.5 transition !no-underline flex flex-col justify-center"
            >
              <div className="flex items-center gap-2 text-xs font-bold text-slate-700">
                <RiGlobalLine size={14} className="text-indigo-600 shrink-0" /> Add Date / Country Rule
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

          {/* Sequence Step Cards */}
          {sequences.length === 0 ? (
            <button
              type="button"
              onClick={onAddStep}
              className="w-full max-w-md rounded-2xl border-2 border-dashed border-emerald-400 bg-emerald-50/70 hover:bg-emerald-50 px-6 py-8 text-center transition shadow-sm"
            >
              <RiAddLine className="mx-auto text-emerald-700 mb-1.5" size={26} />
              <div className="text-sm font-extrabold text-emerald-900">Create Your First Email Step</div>
              <div className="text-xs text-emerald-700 mt-1">
                Opens the step editor drawer to write copy or insert a branded template
              </div>
            </button>
          ) : (
            sequences.map((seq, idx) => {
              const isSelected = selectedIdx === idx;
              const waitDays = Number(seq.wait_days_after_previous || 0);
              const titleText =
                seq.sequence_type === 'personalized'
                  ? seq.fallback_subject || 'Personalized email per lead'
                  : seq.subject || '(Same thread follow-up)';
              const cumDay = sequences
                .slice(0, idx + 1)
                .reduce((acc, s) => acc + Number(s?.wait_days_after_previous || 0), 0);

              return (
                <div key={seq.id ?? idx} className="flex flex-col items-center w-full max-w-2xl">
                  {idx > 0 && (
                    <>
                      <div className="w-0.5 h-4 bg-slate-300" />
                      <div className="rounded-xl border border-slate-200 bg-white px-3.5 py-1.5 shadow-sm flex items-center gap-1.5 text-[11px] font-bold text-slate-700">
                        <RiTimeLine className="text-amber-500" size={14} />
                        Wait {waitDays} day{waitDays === 1 ? '' : 's'} · Day {cumDay}
                      </div>
                      <div className="w-0.5 h-3 bg-slate-300" />
                      <div className="flex flex-wrap items-center justify-center gap-2 sm:gap-3 text-[10px] font-bold">
                        <span className="px-2.5 py-0.5 rounded-full bg-emerald-50 text-emerald-700 border border-emerald-200 whitespace-nowrap">
                          No Reply → Continue
                        </span>
                        <span className="px-2.5 py-0.5 rounded-full bg-rose-50 text-rose-700 border border-rose-200 inline-flex items-center gap-1 whitespace-nowrap">
                          <RiInboxLine size={11} /> Replied → Stop &amp; Unibox
                        </span>
                      </div>
                      <div className="w-0.5 h-4 bg-slate-300" />
                    </>
                  )}

                  {/* Spacious, non-squished Step Card with direct CRUD actions */}
                  <div
                    role="button"
                    tabIndex={0}
                    onClick={() => onSelectStep?.(idx)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault();
                        onSelectStep?.(idx);
                      }
                    }}
                    className={`w-full max-w-lg text-left rounded-2xl border-2 px-5 py-4 bg-white shadow-sm transition cursor-pointer group ${
                      isSelected
                        ? 'border-[#062056] ring-4 ring-[#062056]/10'
                        : 'border-slate-200 hover:border-indigo-400 hover:shadow-md'
                    }`}
                  >
                    {/* Row 1: Step Badge + Type + Direct CRUD Action Buttons */}
                    <div className="flex items-center justify-between gap-3">
                      <div className="flex items-center gap-2 min-w-0">
                        <span className="w-7 h-7 rounded-lg bg-[#062056] text-[#84F500] text-xs font-extrabold flex items-center justify-center shrink-0">
                          {idx + 1}
                        </span>
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="text-xs font-extrabold text-[#062056] whitespace-nowrap">
                            Step {idx + 1}
                          </span>
                          <span className="px-2 py-0.5 rounded-md bg-sky-50 text-sky-700 border border-sky-200 text-[10px] font-bold whitespace-nowrap">
                            {seq.is_html ? 'Branded HTML' : 'Plain Email'}
                          </span>
                          {seq.sequence_type === 'personalized' && (
                            <span className="px-2 py-0.5 rounded-md bg-purple-50 text-purple-700 border border-purple-200 text-[10px] font-bold whitespace-nowrap">
                              Personalized
                            </span>
                          )}
                          {idx === 0 && (
                            <span className="px-2 py-0.5 rounded-md bg-slate-100 text-slate-600 text-[10px] font-semibold whitespace-nowrap">
                              Day 0 · Start
                            </span>
                          )}
                        </div>
                      </div>

                      {/* Direct CRUD actions (stopPropagation so card click isn't double-triggered) */}
                      <div className="flex items-center gap-1 shrink-0" onClick={(e) => e.stopPropagation()}>
                        <button
                          type="button"
                          onClick={() => onEditStep?.(seq, idx)}
                          title="Edit step"
                          aria-label={`Edit step ${idx + 1}`}
                          className="p-1.5 rounded-lg text-slate-500 hover:text-[#062056] hover:bg-slate-100 transition"
                        >
                          <RiEditLine size={16} />
                        </button>
                        <button
                          type="button"
                          onClick={() => onPreviewStep?.(seq)}
                          title="Preview email"
                          aria-label={`Preview step ${idx + 1}`}
                          className="p-1.5 rounded-lg text-slate-500 hover:text-sky-700 hover:bg-sky-50 transition"
                        >
                          <RiEyeLine size={16} />
                        </button>
                        <button
                          type="button"
                          onClick={() => onDeleteStep?.(seq)}
                          title="Delete step"
                          aria-label={`Delete step ${idx + 1}`}
                          className="p-1.5 rounded-lg text-slate-400 hover:text-rose-600 hover:bg-rose-50 transition"
                        >
                          <RiDeleteBinLine size={16} />
                        </button>
                      </div>
                    </div>

                    {/* Row 2: Subject */}
                    <div className="text-sm font-bold text-slate-800 mt-2.5 truncate">
                      {titleText}
                    </div>

                    {/* Row 3: Safety note + click hint */}
                    <div className="mt-2.5 pt-2.5 border-t border-slate-100 flex flex-wrap items-center justify-between gap-2 text-[11px]">
                      <span className="inline-flex items-center gap-1 text-emerald-700 font-semibold whitespace-nowrap">
                        <RiShieldCheckLine size={13} /> Visible Unsubscribe auto-enforced
                      </span>
                      <span className="text-slate-400 font-semibold group-hover:text-indigo-600 transition whitespace-nowrap">
                        Click to open editor →
                      </span>
                    </div>
                  </div>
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
                className="inline-flex items-center gap-1.5 px-4 py-2 rounded-full border-2 border-dashed border-slate-400 bg-white hover:border-[#062056] hover:text-[#062056] text-xs font-bold text-slate-600 transition shadow-sm"
                title="Add follow-up step"
              >
                <RiAddLine size={15} /> Add Follow-Up Step
              </button>
              <div className="w-0.5 h-4 bg-slate-300" />
              <div className="rounded-full bg-slate-100 border border-slate-200 px-3.5 py-1 text-[11px] font-semibold text-slate-500 inline-flex items-center gap-1.5">
                <RiCheckLine size={13} className="text-emerald-600" /> End Sequence
              </div>
            </>
          )}
        </div>

        {/* Right Shortcuts Sidebar */}
        <aside className="lg:col-span-3 border-t lg:border-t-0 lg:border-l border-slate-200 bg-white p-4 space-y-2.5">
          <div className="text-xs font-extrabold uppercase tracking-wider text-slate-500 mb-1">
            Shortcuts
          </div>
          <button
            type="button"
            onClick={onAddStep}
            className="w-full flex items-center gap-2.5 px-3 py-2.5 rounded-xl border border-slate-200 bg-[#F8FAFC] hover:border-[#062056] text-xs font-semibold text-slate-800 transition text-left"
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
          <div className="pt-2 border-t border-slate-100 text-[11px] text-slate-500 leading-relaxed space-y-1.5">
            <p>
              <strong className="text-slate-700">Tip:</strong> Clicking <strong>Add Step</strong> or any card opens the full email &amp; template editor in a slide-over drawer — no scrolling down.
            </p>
            <p>
              <strong className="text-slate-700">Safety built-in:</strong> every email includes a visible unsubscribe link and respects stop-on-reply.
            </p>
          </div>
        </aside>
      </div>
    </div>
  );
}
