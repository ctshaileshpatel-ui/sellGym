import { useState } from 'react';
import { RiBracesLine, RiSparklingLine, RiArrowDownSLine, RiArrowUpSLine } from 'react-icons/ri';

const DEFAULT_VARS = [
  { key: 'first_name', label: 'First Name', group: 'Lead', token: '{{first_name}}' },
  { key: 'last_name', label: 'Last Name', group: 'Lead', token: '{{last_name}}' },
  { key: 'name', label: 'Full Name', group: 'Lead', token: '{{name}}' },
  { key: 'email', label: 'Email', group: 'Lead', token: '{{email}}' },
  { key: 'company_name', label: 'Company Name', group: 'Company', token: '{{company_name}}' },
  { key: 'company', label: 'Company (Alias)', group: 'Company', token: '{{company}}' },
  { key: 'website', label: 'Website', group: 'Company', token: '{{website}}' },
  { key: 'job_title', label: 'Job Title', group: 'Lead', token: '{{job_title}}' },
  { key: 'sender_name', label: 'Sender Name', group: 'Sender', token: '{{sender_name}}' },
  { key: 'unsubscribe_link', label: 'Unsubscribe Link', group: 'Compliance', token: '{{unsubscribe_link}}' },
  { key: 'spintax', label: 'Random / Spintax', group: 'Dynamic', token: '{{random: Quick idea | Brief question}}' },
  { key: 'fallback_demo', label: 'With Fallback', group: 'Dynamic', token: '{{first_name | there}}' },
];

/**
 * Grouped interactive personalization variable picker.
 * Clicking any chip calls onInsert(token, item) to insert at cursor position.
 */
export default function VariablePickerBar({
  onInsert,
  compact = false,
  title = 'Insert Personalization Variable',
  variables = null,
}) {
  const [expanded, setExpanded] = useState(!compact);
  const [justInserted, setJustInserted] = useState('');

  const items = Array.isArray(variables) && variables.length > 0
    ? [
        ...variables.map((v) => ({
          key: v.key,
          label: v.label || v.key,
          group: v.group || 'Lead',
          token: `{{${v.key}}}`,
        })),
        { key: 'spintax', label: 'Spintax', group: 'Dynamic', token: '{{random: Quick idea | Brief question}}' },
      ]
    : DEFAULT_VARS;

  const visibleItems = expanded ? items : items.slice(0, 6);

  const handleClick = (item) => {
    onInsert?.(item.token, item);
    setJustInserted(item.key);
    setTimeout(() => setJustInserted((prev) => (prev === item.key ? '' : prev)), 1100);
  };

  return (
    <div className="rounded-xl border border-slate-200/90 bg-slate-50/80 px-3 py-2.5">
      <div className="flex items-center justify-between gap-2 mb-2">
        <div className="flex items-center gap-1.5 text-xs font-semibold text-[#062056]">
          <RiBracesLine size={14} className="text-emerald-600" />
          <span>{title}</span>
          <span className="hidden sm:inline text-[11px] font-normal text-slate-500">
            — Auto-fallback prevents raw {'{{...}}'}
          </span>
        </div>
        {items.length > 6 && (
          <button
            type="button"
            onClick={() => setExpanded((v) => !v)}
            className="text-[11px] font-medium text-[#0B2F70] hover:text-[#062056] flex items-center gap-0.5 px-1.5 py-0.5 rounded hover:bg-slate-200/60"
          >
            {expanded ? (
              <>Show less <RiArrowUpSLine size={14} /></>
            ) : (
              <>All variables ({items.length}) <RiArrowDownSLine size={14} /></>
            )}
          </button>
        )}
      </div>

      <div className="flex flex-wrap gap-1.5">
        {visibleItems.map((item) => {
          const copied = justInserted === item.key;
          return (
            <button
              key={item.key}
              type="button"
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => handleClick(item)}
              title={`Insert ${item.token}`}
              className={`px-2 py-1 rounded-lg border text-[11px] font-medium transition-all flex items-center gap-1 ${
                copied
                  ? 'bg-emerald-600 text-white border-emerald-600 shadow-xs'
                  : 'bg-white text-slate-700 border-slate-200 hover:border-[#0B2F70]/40 hover:bg-[#062056]/5 hover:text-[#062056]'
              }`}
            >
              <span className="font-mono text-[10px] opacity-80">
                {item.key === 'spintax' ? '{{random}}' : `{{${item.key}}}`}
              </span>
              {!compact && <span className="text-slate-400">· {item.label}</span>}
            </button>
          );
        })}
      </div>

      {expanded && (
        <div className="mt-2 pt-1.5 border-t border-slate-200/70 flex items-center gap-1.5 text-[11px] text-slate-500">
          <RiSparklingLine size={13} className="text-amber-500 shrink-0" />
          <span>
            Tip: Use <code className="px-1 py-0.5 bg-white border border-slate-200 rounded text-[10px]">{'{{company_name | your team}}'}</code> for custom inline fallback copy.
          </span>
        </div>
      )}
    </div>
  );
}
