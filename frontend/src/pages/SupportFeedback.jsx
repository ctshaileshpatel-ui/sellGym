import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  RiCheckLine,
  RiCustomerService2Line,
  RiFeedbackLine,
  RiBugLine,
  RiMailSendLine,
  RiBankCardLine,
  RiShieldKeyholeLine,
  RiStarFill,
  RiArrowLeftLine,
  RiInboxArchiveLine,
} from 'react-icons/ri';
import BrandLogo from '../components/BrandLogo';
import { useAuth } from '../context/AuthContext';
import { api } from '../api';

const CATEGORIES = [
  { id: 'feedback', label: 'Feedback & Ideas', icon: RiFeedbackLine },
  { id: 'support', label: 'Technical Support', icon: RiCustomerService2Line },
  { id: 'bug', label: 'Report a Bug', icon: RiBugLine },
  { id: 'contact', label: 'General / Sales', icon: RiMailSendLine },
  { id: 'billing', label: 'Billing / Refund', icon: RiBankCardLine },
  { id: 'security', label: 'Security / Abuse', icon: RiShieldKeyholeLine },
];

const IMPROVE_AREAS = [
  'Email Templates',
  'Follow-Up Sequences',
  'Deliverability & Health',
  'Pricing & Billing',
  'Onboarding & UX',
  'Reporting & Analytics',
  'Contacts & CSV Import',
  'Integrations & API',
];

export default function SupportFeedback() {
  const { user } = useAuth();
  const isAdmin = Boolean(user?.is_super_admin || user?.is_admin);

  const [tab, setTab] = useState('submit');
  const [category, setCategory] = useState('feedback');
  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const [company, setCompany] = useState('');
  const [priority, setPriority] = useState('normal');
  const [rating, setRating] = useState(0);
  const [areas, setAreas] = useState([]);
  const [subject, setSubject] = useState('');
  const [message, setMessage] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');
  const [success, setSuccess] = useState(null);

  const [adminItems, setAdminItems] = useState([]);
  const [adminLoading, setAdminLoading] = useState(false);

  useEffect(() => {
    if (user) {
      setName((prev) => prev || user.full_name || user.username || '');
      setEmail((prev) => prev || user.email || '');
    }
  }, [user]);

  useEffect(() => {
    if (isAdmin && tab === 'inbox') {
      setAdminLoading(true);
      api
        .get('/admin/support/submissions?limit=100')
        .then((res) => setAdminItems(res?.items || []))
        .catch(() => setAdminItems([]))
        .finally(() => setAdminLoading(false));
    }
  }, [isAdmin, tab]);

  const toggleArea = (a) => {
    setAreas((prev) => (prev.includes(a) ? prev.filter((x) => x !== a) : [...prev, a]));
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    setError('');
    setSubmitting(true);
    try {
      const res = await fetch('/api/public/support', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          category,
          name,
          email,
          company: company || null,
          priority,
          rating: rating || null,
          improve_areas: areas,
          subject,
          message,
          page_url: window.location.href,
          source: 'app',
          website: '',
        }),
      });
      const json = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(json.detail || 'Could not send your message.');
      }
      setSuccess(json);
      setSubject('');
      setMessage('');
      setAreas([]);
      setRating(0);
    } catch (err) {
      setError(err?.message || 'Could not send your message right now.');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="min-h-screen bg-gradient-to-br from-slate-50 via-white to-lime-50/40 text-slate-900 px-4 py-8 sm:py-10">
      <div className="max-w-4xl mx-auto space-y-6">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="flex items-center gap-4">
            <Link to={user ? '/dashboard' : '/'} className="inline-flex items-center gap-1.5 text-xs font-bold text-[#062056] hover:underline">
              <RiArrowLeftLine />
              {user ? 'Back to Dashboard' : 'Home'}
            </Link>
            <BrandLogo variant="full" />
          </div>
          {isAdmin && (
            <div className="flex gap-2 bg-slate-100 p-1 rounded-xl border border-slate-200">
              <button
                type="button"
                onClick={() => setTab('submit')}
                className={`px-3 py-1.5 rounded-lg text-xs font-bold transition ${tab === 'submit' ? 'bg-[#062056] text-white' : 'text-slate-600'}`}
              >
                Submit Form
              </button>
              <button
                type="button"
                onClick={() => setTab('inbox')}
                className={`inline-flex items-center gap-1 px-3 py-1.5 rounded-lg text-xs font-bold transition ${tab === 'inbox' ? 'bg-[#062056] text-white' : 'text-slate-600'}`}
              >
                <RiInboxArchiveLine />
                Admin Inbox
              </button>
            </div>
          )}
        </div>

        <div className="bg-white rounded-3xl border border-slate-200 shadow-lg p-6 sm:p-8 space-y-6">
          <div>
            <span className="inline-flex items-center gap-1.5 rounded-full bg-lime-100 border border-[#84F500]/50 px-3 py-1 text-xs font-bold text-[#062056]">
              All-in-One Support · Contact · Feedback
            </span>
            <h1 className="text-2xl sm:text-3xl font-extrabold text-[#062056] mt-2">
              {tab === 'inbox' ? 'Support & Feedback Inbox' : 'How can we help or improve sellGym?'}
            </h1>
            <p className="text-xs sm:text-sm text-slate-600 mt-1">
              {tab === 'inbox'
                ? 'All submissions stored safely in PostgreSQL and forwarded to sellgym.support@gmail.com.'
                : 'Send questions, bugs, or feature ideas straight to sellgym.support@gmail.com.'}
            </p>
          </div>

          {tab === 'inbox' && isAdmin ? (
            adminLoading ? (
              <div className="py-10 text-center text-sm text-slate-500">Loading submissions…</div>
            ) : adminItems.length === 0 ? (
              <div className="py-10 text-center text-sm text-slate-500">No support or feedback submissions yet.</div>
            ) : (
              <div className="space-y-3">
                {adminItems.map((it) => (
                  <div key={it.id} className="rounded-2xl border border-slate-200 bg-slate-50 p-4 space-y-2">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-mono text-xs font-bold text-[#062056]">{it.reference_code}</span>
                        <span className="rounded-full bg-[#062056] text-white px-2 py-0.5 text-[10px] font-bold uppercase">{it.category}</span>
                        <span className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${it.email_delivered ? 'bg-emerald-100 text-emerald-800' : 'bg-amber-100 text-amber-800'}`}>
                          {it.email_delivered ? 'Emailed' : 'Saved Only'}
                        </span>
                        {it.rating ? <span className="text-xs font-bold text-amber-600">★ {it.rating}/5</span> : null}
                      </div>
                      <span className="text-[11px] text-slate-500">{it.created_at ? new Date(it.created_at).toLocaleString() : ''}</span>
                    </div>
                    <div className="text-sm font-bold text-slate-900">{it.subject}</div>
                    <div className="text-xs text-slate-700 whitespace-pre-wrap">{it.message}</div>
                    <div className="text-[11px] text-slate-500 pt-1">
                      From: <strong>{it.name}</strong> ({it.email}){it.company ? ` · ${it.company}` : ''}
                      {it.improve_areas?.length ? ` · Areas: ${it.improve_areas.join(', ')}` : ''}
                    </div>
                  </div>
                ))}
              </div>
            )
          ) : success ? (
            <div className="rounded-2xl border border-emerald-200 bg-emerald-50 p-6 text-center space-y-3">
              <div className="mx-auto h-12 w-12 rounded-full bg-emerald-600 text-white flex items-center justify-center">
                <RiCheckLine className="text-2xl" />
              </div>
              <h2 className="text-xl font-extrabold text-emerald-950">Thank you — received!</h2>
              <p className="text-sm text-emerald-900">{success.message}</p>
              <div className="inline-block rounded-xl bg-white border border-emerald-200 px-4 py-2 text-xs font-mono font-bold text-[#062056]">
                Ref: {success.reference_code}
              </div>
              <div>
                <button
                  type="button"
                  onClick={() => setSuccess(null)}
                  className="mt-2 rounded-xl bg-[#062056] text-white text-xs font-bold px-5 py-2.5 hover:bg-[#0B2F70]"
                >
                  Send Another Message
                </button>
              </div>
            </div>
          ) : (
            <form onSubmit={handleSubmit} className="space-y-5">
              <div className="grid grid-cols-2 sm:grid-cols-3 gap-2.5">
                {CATEGORIES.map((c) => {
                  const Icon = c.icon;
                  const active = category === c.id;
                  return (
                    <button
                      key={c.id}
                      type="button"
                      onClick={() => setCategory(c.id)}
                      className={`inline-flex items-center gap-2 rounded-xl border-2 px-3 py-2.5 text-xs font-bold transition text-left ${
                        active
                          ? 'border-[#062056] bg-[#062056] text-white'
                          : 'border-slate-200 bg-white text-slate-700 hover:border-[#062056]/40'
                      }`}
                    >
                      <Icon className="text-base shrink-0" />
                      <span>{c.label}</span>
                    </button>
                  );
                })}
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                <div>
                  <label className="block text-xs font-bold text-[#062056] mb-1">Name *</label>
                  <input required value={name} onChange={(e) => setName(e.target.value)} className="w-full rounded-xl border border-slate-300 px-3.5 py-2.5 text-sm" placeholder="Your name" />
                </div>
                <div>
                  <label className="block text-xs font-bold text-[#062056] mb-1">Email *</label>
                  <input required type="email" value={email} onChange={(e) => setEmail(e.target.value)} className="w-full rounded-xl border border-slate-300 px-3.5 py-2.5 text-sm" placeholder="you@company.com" />
                </div>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                <div>
                  <label className="block text-xs font-bold text-[#062056] mb-1">Company (optional)</label>
                  <input value={company} onChange={(e) => setCompany(e.target.value)} className="w-full rounded-xl border border-slate-300 px-3.5 py-2.5 text-sm" placeholder="Company name" />
                </div>
                <div>
                  <label className="block text-xs font-bold text-[#062056] mb-1">Priority</label>
                  <select value={priority} onChange={(e) => setPriority(e.target.value)} className="w-full rounded-xl border border-slate-300 bg-white px-3.5 py-2.5 text-sm">
                    <option value="low">Low — Idea or suggestion</option>
                    <option value="normal">Normal — Standard request</option>
                    <option value="high">High — Blocking my work</option>
                  </select>
                </div>
              </div>

              {category !== 'security' && (
                <div className="rounded-2xl border border-slate-200 bg-slate-50 p-4 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2">
                  <div className="text-xs font-bold text-[#062056]">Rate your experience (optional)</div>
                  <div className="flex items-center gap-1">
                    {[1, 2, 3, 4, 5].map((n) => (
                      <button key={n} type="button" onClick={() => setRating(n)} aria-label={`${n} stars`}>
                        <RiStarFill className={`text-2xl ${n <= rating ? 'text-amber-400' : 'text-slate-300'}`} />
                      </button>
                    ))}
                  </div>
                </div>
              )}

              <div>
                <div className="text-xs font-bold text-[#062056] mb-2">Areas to improve (optional)</div>
                <div className="flex flex-wrap gap-2">
                  {IMPROVE_AREAS.map((a) => {
                    const on = areas.includes(a);
                    return (
                      <button
                        key={a}
                        type="button"
                        onClick={() => toggleArea(a)}
                        className={`rounded-full border px-3 py-1.5 text-xs font-semibold transition ${
                          on
                            ? 'border-[#062056] bg-[#84F500] text-[#062056] font-bold'
                            : 'border-slate-300 bg-white text-slate-700 hover:border-[#062056]'
                        }`}
                      >
                        {a}
                      </button>
                    );
                  })}
                </div>
              </div>

              <div>
                <label className="block text-xs font-bold text-[#062056] mb-1">Subject *</label>
                <input required minLength={3} value={subject} onChange={(e) => setSubject(e.target.value)} className="w-full rounded-xl border border-slate-300 px-3.5 py-2.5 text-sm" placeholder="Short summary" />
              </div>

              <div>
                <label className="block text-xs font-bold text-[#062056] mb-1">Details *</label>
                <textarea required minLength={10} rows={5} value={message} onChange={(e) => setMessage(e.target.value)} className="w-full rounded-xl border border-slate-300 px-3.5 py-2.5 text-sm" placeholder="Tell us what you need, what happened, or what you want improved..." />
              </div>

              {error && (
                <div className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs font-semibold text-rose-800">{error}</div>
              )}

              <button
                type="submit"
                disabled={submitting}
                className="inline-flex items-center gap-2 rounded-2xl bg-[#062056] hover:bg-[#0B2F70] disabled:opacity-60 text-white font-extrabold text-sm px-6 py-3.5 transition"
              >
                {submitting ? 'Sending…' : 'Send to sellgym.support@gmail.com'}
              </button>
            </form>
          )}
        </div>
      </div>
    </div>
  );
}
