import { useState, useRef, useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import { RiCustomerService2Line, RiCloseLine, RiSendPlane2Line, RiArrowRightUpLine } from 'react-icons/ri';

const KNOWLEDGE_BASE = [
  {
    match: /inbox|gmail|smtp|oauth|resend|brevo|sendgrid|connect/i,
    answer:
      'Go to Inboxes → Add Inbox. You can connect Gmail via Google OAuth, standard SMTP/IMAP, or an HTTP Email API (Resend, Brevo, SendGrid). Set a safe cap of 20–50 emails/day with Ramp-Up enabled.',
    action: { label: 'Open Inboxes', to: '/inboxes' },
  },
  {
    match: /follow|step|sequence|completed|not sending|queue/i,
    answer:
      'To add follow-ups, open your Campaign → Sequences → Add Step and set Wait Days (e.g. 3 days). Leave the subject blank on follow-ups so replies thread cleanly under Step 1. Adding a step automatically schedules follow-ups for active and previously completed leads.',
    action: { label: 'View Campaigns', to: '/campaigns' },
  },
  {
    match: /write|template|subject|copy|cold email|spam|open/i,
    answer:
      'Keep subject lines 2–4 words, email copy under 90 words, and use {first_name} and {company} merge tags. Avoid attachments and spammy hype words. Preview your formatting anytime using Send Test Email.',
    action: { label: 'Open Email Writing Guide', to: '/deliverability-tips' },
  },
  {
    match: /reply|unibox|stop|notification/i,
    answer:
      'Replies from prospects sync into Unibox automatically. When a lead replies in a campaign with Stop on Reply enabled, sellGym pauses their remaining queued follow-ups.',
    action: { label: 'Open Unibox', to: '/unibox' },
  },
  {
    match: /price|pricing|plan|trial|billing|support|help|yearly|monthly|solo|agency/i,
    answer:
      'sellGym starts with a 14-day free trial (2 inboxes, 500 emails, 500 contacts, no card required). Upgrade anytime to Solo ($20.99/mo or $209/yr for 5 inboxes) or Agency ($49/mo or $490/yr for 10 inboxes). Email sellgym.support@gmail.com for help.',
    action: { label: 'Open Billing & Plans', to: '/billing' },
  },
];

const QUICK_PROMPTS = [
  'How do I add follow-ups?',
  'How to write cold emails?',
  'Connect Gmail / SMTP',
  'Billing & support',
];

export default function HelpChatWidget() {
  const [open, setOpen] = useState(false);
  const [input, setInput] = useState('');
  const [messages, setMessages] = useState([
    {
      from: 'bot',
      text: 'Hi! I am the sellGym Guide. Ask how to connect inboxes, write cold emails, schedule follow-ups, or troubleshoot sending.',
      action: null,
    },
  ]);
  const listRef = useRef(null);
  const navigate = useNavigate();

  useEffect(() => {
    if (listRef.current) {
      listRef.current.scrollTop = listRef.current.scrollHeight;
    }
  }, [messages, open]);

  function ask(text) {
    const clean = (text || '').trim();
    if (!clean) return;
    const hit = KNOWLEDGE_BASE.find(item => item.match.test(clean));
    const reply = hit
      ? { from: 'bot', text: hit.answer, action: hit.action }
      : {
          from: 'bot',
          text: 'Check our Deliverability & Email Writing Guide inside the app, or reach support anytime at sellgym.support@gmail.com.',
          action: { label: 'Open Email Guide', to: '/deliverability-tips' },
        };
    setMessages(prev => [...prev, { from: 'user', text: clean }, reply]);
    setInput('');
  }

  return (
    <div className="fixed bottom-4 right-4 z-50">
      {open && (
        <div className="mb-3 w-80 sm:w-96 rounded-2xl border border-slate-200 bg-white shadow-2xl overflow-hidden flex flex-col">
          <div className="bg-[#062056] text-white px-4 py-3 flex items-center justify-between">
            <div>
              <div className="text-sm font-bold flex items-center gap-1.5">
                <span className="h-2 w-2 rounded-full bg-[#84F500]" />
                sellGym Assistant
              </div>
              <div className="text-[11px] text-slate-300">Setup guide, copywriting tips &amp; help</div>
            </div>
            <button
              type="button"
              onClick={() => setOpen(false)}
              aria-label="Close help assistant"
              className="text-slate-300 hover:text-white p-1 rounded"
            >
              <RiCloseLine size={18} />
            </button>
          </div>

          <div ref={listRef} className="p-3 space-y-2.5 max-h-72 overflow-y-auto bg-slate-50 text-xs">
            {messages.map((m, idx) => (
              <div
                key={idx}
                className={
                  m.from === 'user'
                    ? 'ml-8 rounded-xl bg-[#062056] text-white p-2.5 leading-relaxed'
                    : 'mr-4 rounded-xl bg-white border border-slate-200 text-slate-700 p-2.5 leading-relaxed space-y-2'
                }
              >
                <p>{m.text}</p>
                {m.action && (
                  <button
                    type="button"
                    onClick={() => {
                      navigate(m.action.to);
                      setOpen(false);
                    }}
                    className="inline-flex items-center gap-1 text-[11px] font-bold text-[#0B2F70] hover:underline"
                  >
                    <span>{m.action.label}</span>
                    <RiArrowRightUpLine size={13} />
                  </button>
                )}
              </div>
            ))}
          </div>

          <div className="px-3 py-2 flex flex-wrap gap-1.5 border-t border-slate-100 bg-white">
            {QUICK_PROMPTS.map(prompt => (
              <button
                key={prompt}
                type="button"
                onClick={() => ask(prompt)}
                className="rounded-full bg-slate-100 hover:bg-slate-200 px-2.5 py-1 text-[11px] font-medium text-[#062056]"
              >
                {prompt}
              </button>
            ))}
          </div>

          <form
            onSubmit={e => {
              e.preventDefault();
              ask(input);
            }}
            className="p-2.5 border-t border-slate-200 bg-white flex gap-2"
          >
            <input
              type="text"
              value={input}
              onChange={e => setInput(e.target.value)}
              placeholder="Ask how to setup campaigns..."
              className="flex-1 rounded-xl border border-slate-200 px-3 py-1.5 text-xs focus:outline-none focus:border-[#062056]"
            />
            <button
              type="submit"
              aria-label="Send question"
              className="rounded-xl bg-[#062056] text-white px-3 py-1.5 text-xs font-semibold hover:bg-[#0B2F70]"
            >
              <RiSendPlane2Line size={14} />
            </button>
          </form>
        </div>
      )}

      <button
        type="button"
        onClick={() => setOpen(v => !v)}
        className="ml-auto flex items-center gap-2 rounded-full bg-[#062056] text-white px-4 py-2.5 text-xs font-bold shadow-xl ring-2 ring-[#84F500] hover:bg-[#0B2F70] transition-transform hover:-translate-y-0.5"
      >
        <RiCustomerService2Line size={16} className="text-[#84F500]" />
        <span>Help &amp; Guide</span>
      </button>
    </div>
  );
}
