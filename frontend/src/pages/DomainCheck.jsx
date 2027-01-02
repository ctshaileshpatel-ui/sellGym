import { useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import {
  RiShieldCheckLine,
  RiAlertLine,
  RiCloseCircleLine,
  RiQuestionLine,
  RiSearchLine,
  RiFileCopyLine,
  RiCheckLine,
  RiArrowRightLine,
  RiLockLine,
  RiMailCheckLine,
} from 'react-icons/ri';
import BrandLogo from '../components/BrandLogo';

const BADGE_STYLE = {
  PASS: {
    label: 'Pass',
    cls: 'bg-emerald-50 text-emerald-800 border-emerald-200',
    icon: RiShieldCheckLine,
  },
  WARNING: {
    label: 'Attention',
    cls: 'bg-amber-50 text-amber-800 border-amber-200',
    icon: RiAlertLine,
  },
  FAIL: {
    label: 'Fix Needed',
    cls: 'bg-rose-50 text-rose-800 border-rose-200',
    icon: RiCloseCircleLine,
  },
  UNKNOWN: {
    label: 'Unknown',
    cls: 'bg-slate-100 text-slate-700 border-slate-200',
    icon: RiQuestionLine,
  },
};

function CheckPill({ status }) {
  const m = BADGE_STYLE[status] || BADGE_STYLE.UNKNOWN;
  const Icon = m.icon;
  return (
    <span className={`inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-xs font-semibold border ${m.cls}`}>
      <Icon className="text-sm" />
      {m.label}
    </span>
  );
}

function gradeTone(score) {
  if (score >= 80) return 'from-emerald-600 to-emerald-500 text-white';
  if (score >= 55) return 'from-amber-500 to-amber-400 text-slate-950';
  return 'from-rose-600 to-rose-500 text-white';
}

export default function DomainCheck() {
  const [searchParams, setSearchParams] = useSearchParams();
  const [domainInput, setDomainInput] = useState(searchParams.get('d') || '');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [result, setResult] = useState(null);
  const [copiedKey, setCopiedKey] = useState('');

  const runCheck = async (raw) => {
    const cleaned = (raw || '').trim();
    if (!cleaned) {
      setError('Enter a domain name like acme.com.');
      return;
    }
    setLoading(true);
    setError('');
    try {
      const res = await fetch('/api/public/domain-check', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ domain: cleaned }),
      });
      const json = await res.json().catch(() => ({}));
      if (!res.ok) {
        setError(json.detail || 'Could not check that domain.');
        setResult(null);
        return;
      }
      setResult(json);
      setSearchParams({ d: json.domain }, { replace: true });
    } catch {
      setError('Network error while checking domain. Please try again.');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    const initial = searchParams.get('d');
    if (initial && !result && !loading) {
      runCheck(initial);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const copyText = (key, text) => {
    navigator.clipboard?.writeText(text).then(() => {
      setCopiedKey(key);
      setTimeout(() => setCopiedKey(''), 1800);
    }).catch(() => {});
  };

  return (
    <div className="min-h-screen bg-gradient-to-br from-slate-50 via-white to-lime-50/40 text-slate-900 px-4 py-8 sm:py-12">
      <div className="max-w-4xl mx-auto space-y-6">
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
          <Link to="/" className="inline-flex items-center">
            <BrandLogo variant="full" />
          </Link>
          <div className="flex items-center gap-3">
            <Link
              to="/login"
              className="text-sm font-semibold text-[#062056] hover:underline"
            >
              Sign in
            </Link>
            <Link
              to="/signup"
              className="inline-flex items-center gap-1.5 rounded-xl bg-[#062056] px-4 py-2 text-sm font-semibold text-white hover:bg-[#0b317d] transition"
            >
              Start free trial
              <RiArrowRightLine />
            </Link>
          </div>
        </div>

        <div className="bg-white rounded-2xl border border-slate-200 shadow-lg p-5 sm:p-8 space-y-5">
          <div className="space-y-2">
            <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-50 border border-emerald-200 px-3 py-1 text-xs font-semibold text-emerald-800">
              <RiMailCheckLine />
              Free Public Check · No Login Required
            </span>
            <h1 className="text-2xl sm:text-3xl font-bold tracking-tight text-[#062056]">
              Domain &amp; Email Health Check
            </h1>
            <p className="text-sm text-slate-600 max-w-2xl">
              Check MX, SPF, DMARC, common DKIM selectors, HTTPS TLS certificates, and baseline security headers in seconds — with plain-language fixes and an embeddable badge.
            </p>
          </div>

          <form
            onSubmit={(e) => {
              e.preventDefault();
              runCheck(domainInput);
            }}
            className="flex flex-col sm:flex-row gap-3"
          >
            <div className="relative flex-1">
              <RiSearchLine className="absolute left-3.5 top-1/2 -translate-y-1/2 text-slate-400 text-lg" />
              <input
                type="text"
                value={domainInput}
                onChange={(e) => setDomainInput(e.target.value)}
                placeholder="Enter domain (e.g. yourcompany.com)"
                className="w-full pl-10 pr-4 py-3 rounded-xl border border-slate-300 text-sm focus:outline-none focus:ring-2 focus:ring-[#062056]/25 focus:border-[#062056]"
              />
            </div>
            <button
              type="submit"
              disabled={loading}
              className="rounded-xl bg-[#062056] hover:bg-[#0b317d] disabled:opacity-60 text-white font-semibold text-sm px-6 py-3 transition shrink-0"
            >
              {loading ? 'Checking…' : 'Check Domain'}
            </button>
          </form>

          {error && (
            <div className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800 flex items-center gap-2">
              <RiCloseCircleLine className="shrink-0 text-lg" />
              <span>{error}</span>
            </div>
          )}

          {result && (
            <div className="space-y-6 pt-2">
              {/* Summary banner */}
              <div className="grid grid-cols-1 md:grid-cols-3 gap-4 items-stretch">
                <div className={`rounded-2xl bg-gradient-to-br ${gradeTone(result.score)} p-5 flex flex-col justify-between`}>
                  <div className="text-xs font-semibold uppercase tracking-wide opacity-90">
                    Public Hygiene Grade
                  </div>
                  <div className="flex items-baseline gap-3 mt-2">
                    <span className="text-5xl font-black leading-none">{result.grade}</span>
                    <span className="text-lg font-bold opacity-95">{result.score}/100</span>
                  </div>
                  <div className="text-xs opacity-90 mt-3 truncate">{result.domain}</div>
                </div>

                <div className="md:col-span-2 rounded-2xl border border-slate-200 bg-slate-50 p-5 space-y-2.5">
                  <div className="text-sm font-bold text-[#062056]">
                    {result.founder_brief?.headline}
                  </div>
                  <p className="text-xs text-slate-700">
                    <strong className="text-emerald-800">Good news:</strong>{' '}
                    {result.founder_brief?.good_news}
                  </p>
                  <p className="text-xs text-slate-700">
                    <strong className="text-amber-800">Attention:</strong>{' '}
                    {result.founder_brief?.attention_needed}
                  </p>
                  <p className="text-xs text-slate-700">
                    <strong className="text-[#062056]">Next step:</strong>{' '}
                    {result.founder_brief?.action_for_owner}
                  </p>
                </div>
              </div>

              {/* Check breakdown */}
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                {(result.breakdown || []).map((item) => (
                  <div
                    key={item.name}
                    className="rounded-xl border border-slate-200 bg-white p-4 flex flex-col justify-between gap-2"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-sm font-semibold text-slate-900">{item.name}</span>
                      <CheckPill status={item.status} />
                    </div>
                    <p className="text-xs text-slate-600 leading-relaxed">{item.reason}</p>
                  </div>
                ))}
              </div>

              {/* Copy-paste fixes */}
              {(result.fixes || []).length > 0 && (
                <div className="space-y-3">
                  <h2 className="text-sm font-bold text-[#062056]">Recommended DNS &amp; Header Fixes</h2>
                  <div className="space-y-3">
                    {result.fixes.map((fix) => {
                      const key = `fix-${fix.area}`;
                      return (
                        <div key={key} className="rounded-xl border border-slate-200 bg-slate-950 text-slate-100 p-4 space-y-2">
                          <div className="flex items-center justify-between gap-2">
                            <span className="text-xs font-semibold text-lime-300">
                              {fix.area} · {fix.title}
                            </span>
                            <button
                              type="button"
                              onClick={() => copyText(key, fix.snippet)}
                              className="inline-flex items-center gap-1 text-xs text-slate-300 hover:text-white"
                            >
                              {copiedKey === key ? <RiCheckLine /> : <RiFileCopyLine />}
                              {copiedKey === key ? 'Copied' : 'Copy'}
                            </button>
                          </div>
                          <pre className="text-xs overflow-x-auto whitespace-pre-wrap font-mono text-slate-100">
                            {fix.snippet}
                          </pre>
                        </div>
                      );
                    })}
                  </div>
                </div>
              )}

              {/* Embeddable SVG badge */}
              {result.badge?.svg_url && (
                <div className="rounded-2xl border border-slate-200 bg-slate-50 p-5 space-y-3">
                  <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
                    <div>
                      <h2 className="text-sm font-bold text-[#062056]">Embeddable SVG Badge</h2>
                      <p className="text-xs text-slate-600">
                        Add this lightweight badge to your website footer or email signature.
                      </p>
                    </div>
                    <img
                      src={result.badge.svg_url}
                      alt={`sellGym check badge for ${result.domain}`}
                      className="h-7 w-auto"
                    />
                  </div>
                  {result.score >= 80 && (
                    <p className="text-xs font-semibold text-emerald-800">
                      Great score ({result.grade})! Share this badge to earn <strong>+1 free month</strong> for every paying team that joins via your{' '}
                      <Link to="/referrals" className="underline text-[#062056]">Refer &amp; Earn link</Link>.
                    </p>
                  )}
                  <div className="flex items-center gap-2">
                    <code className="flex-1 text-[11px] bg-white border border-slate-200 rounded-lg px-3 py-2 overflow-x-auto text-slate-700 font-mono">
                      {result.badge.embed_html}
                    </code>
                    <button
                      type="button"
                      onClick={() => copyText('badge-html', result.badge.embed_html)}
                      className="shrink-0 inline-flex items-center gap-1 rounded-lg bg-[#062056] text-white text-xs font-semibold px-3 py-2 hover:bg-[#0b317d]"
                    >
                      {copiedKey === 'badge-html' ? <RiCheckLine /> : <RiFileCopyLine />}
                      {copiedKey === 'badge-html' ? 'Copied' : 'Copy HTML'}
                    </button>
                  </div>
                </div>
              )}

              {/* Honest disclaimer */}
              <div className="rounded-xl border border-slate-200 bg-white px-4 py-3 text-xs text-slate-500 flex items-start gap-2">
                <RiLockLine className="text-base shrink-0 mt-0.5 text-slate-400" />
                <span>{result.scope_note}</span>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
