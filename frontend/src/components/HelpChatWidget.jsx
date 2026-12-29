import { useState, useRef, useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import { RiCustomerService2Line, RiCloseLine, RiSendPlane2Line, RiArrowRightUpLine, RiCompass3Line } from 'react-icons/ri';

const KNOWLEDGE_BASE = [
  {
    match: /start|begin|setup|first|new|how does|easy|guide|step/i,
    answer:
      'Simple 4-step flow: (1) Connect an inbox in Inboxes → (2) Add/import contacts in CRM & Dates or Contacts CSV → (3) Customize an animated branded email in Template Studio → (4) Add it to a Campaign visual sequence, review & click Start/Approve!',
    action: { label: 'Open Dashboard Guide', to: '/today' },
  },
  {
    match: /inbox|gmail|smtp|oauth|resend|brevo|sendgrid|connect/i,
    answer:
      'Go to Inboxes → Add Inbox. Connect Gmail via Google OAuth (send-only gmail.send permission), Microsoft 365, or SMTP/IMAP. Start with a safe limit of 20–50 emails/day.',
    action: { label: 'Open Inboxes', to: '/inboxes' },
  },
  {
    match: /template|brand|logo|animated|color|design|studio/i,
    answer:
      'Open Template Studio to pick from 5 animated branded templates, payment reminders, and festival greetings. Plug in your logo, colors, hero image, button link, and social links — then click "Use in Campaign".',
    action: { label: 'Open Template Studio', to: '/templates' },
  },
  {
    match: /festival|country|india|diwali|christmas|holiday|eid|holi|greeting/i,
    answer:
      'In Automations, choose a country-wise festival preset (e.g. Diwali for IN, Christmas for US/GB/AU/CA/DE, Eid for AE/SA/QA). sellGym automatically matches contact country/timezone and sends once per year inside your approved campaign.',
    action: { label: 'Open Automations', to: '/automations' },
  },
  {
    match: /payment|invoice|due|overdue|billing reminder|chase/i,
    answer:
      'Use our Payment Due Reminder, Overdue Invoice (+7d), or Friendly Final Follow-Up templates in Template Studio, and link them to Payment presets in Automations so clients get polite reminders automatically.',
    action: { label: 'Open Payment Templates', to: '/templates' },
  },
  {
    match: /unsubscribe|opt.?out|spam|health|bounce|deliverability|mx|spf|dmarc/i,
    answer:
      'Every outbound campaign email now automatically includes BOTH the RFC 8058 header AND a visible Unsubscribe link in the footer (even if you forget to add one). Visit Email Health to validate contacts and inspect inbox SPF/DKIM/DMARC status.',
    action: { label: 'Open Email Health', to: '/email-health' },
  },
  {
    match: /follow|step|sequence|visual|flow|wait|approve/i,
    answer:
      'Open any Campaign → Sequences to see the Visual Flow Builder (Trigger → Email → Wait → If No Reply → Follow-Up). Click any node to edit copy. Campaigns stay safely paused in DRAFT until you explicitly click Start/Approve.',
    action: { label: 'View Campaigns', to: '/campaigns' },
  },
  {
    match: /reply|unibox|stop|ooo|out of office/i,
    answer:
      'Genuine human replies appear in Unibox and automatically stop remaining queued follow-ups. Out-of-office and bounce notices are separated so your reply metrics stay accurate.',
    action: { label: 'Open Unibox', to: '/unibox' },
  },
  {
    match: /price|pricing|plan|trial|billing|support|yearly|monthly|solo|agency/i,
    answer:
      '14-day free trial (2 inboxes, 500 emails, 500 contacts, no card required). Paid USD plans: Solo ($20.99/mo or $209/yr, 5 inboxes) and Agency ($49/mo or $490/yr, 10 inboxes). Support: sellgym.support@gmail.com.',
    action: { label: 'Open Billing & Plans', to: '/billing' },
  },
];

const QUICK_PROMPTS = [
  'Show me the 4-step setup',
  'Country-wise greetings',
  'Payment follow-ups',
  'Unsubscribe & Email Health',
];

export default function HelpChatWidget() {
  const [open, setOpen] = useState(false);
  const [input, setInput] = useState('');
  const [messages, setMessages] = useState([
    {
      from: 'bot',
      text: 'Hi! Need help setting up sellGym? I can walk you through the 4-step launch flow, branded animated templates, country-wise greetings, payment follow-ups, or visual sequences.',
      action: { label: 'Go to Dashboard', to: '/today' },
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
          text: 'Try asking about "4-step setup", "animated templates", "country greetings", "payment follow-ups", "visual sequence", or "unsubscribe". Or email sellgym.support@gmail.com.',
          action: { label: 'Open Dashboard', to: '/today' },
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
                <RiCompass3Line size={16} className="text-[#84F500]" />
                sellGym Setup Assistant
              </div>
              <div className="text-[11px] text-slate-300">Guided steps, templates, sequences &amp; help</div>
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
              placeholder="Ask anything about sellGym..."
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
        onClick={() => setOpen(o => !o)}
        className="flex items-center gap-2 rounded-full bg-[#062056] hover:bg-[#0B2F70] text-white px-4 py-2.5 shadow-lg text-xs font-bold transition"
      >
        <RiCustomerService2Line size={17} className="text-[#84F500]" />
        <span>{open ? 'Close Guide' : 'Help & Guide'}</span>
      </button>
    </div>
  );
}
