import { useEffect, useState } from 'react';
import { useParams } from 'react-router-dom';
import { RiShieldCheckLine, RiMailCheckLine, RiArrowRightLine } from 'react-icons/ri';
import BrandLogo from '../components/BrandLogo';

export default function SharedReport() {
  const { token } = useParams();
  const [data, setData] = useState(null);
  const [error, setError] = useState('');

  useEffect(() => {
    fetch(`/api/public/reports/${encodeURIComponent(token || '')}`)
      .then(async (r) => {
        if (!r.ok) throw new Error('This shared report was revoked or does not exist.');
        return r.json();
      })
      .then(setData)
      .catch((e) => setError(e.message || 'Could not load report.'));
  }, [token]);

  const m = data?.metrics || {};

  return (
    <div className="min-h-screen bg-gradient-to-br from-slate-50 via-white to-lime-50/40 px-4 py-10 text-slate-900">
      <div className="max-w-3xl mx-auto space-y-6">
        <div className="flex justify-center">
          <BrandLogo variant="full" />
        </div>

        <div className="bg-white rounded-3xl border border-slate-200 shadow-lg p-6 sm:p-8 space-y-6">
          {error ? (
            <div className="py-10 text-center text-sm text-rose-700 font-semibold">{error}</div>
          ) : !data ? (
            <div className="py-10 text-center text-sm text-slate-500">Loading campaign report…</div>
          ) : (
            <>
              <div className="space-y-1">
                <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-50 border border-emerald-200 px-3 py-1 text-xs font-bold text-emerald-800">
                  <RiMailCheckLine /> Read-Only Client Report
                </span>
                <h1 className="text-2xl sm:text-3xl font-extrabold text-[#062056] pt-1">{data.title}</h1>
                <p className="text-xs text-slate-500">
                  Snapshot generated {new Date(data.generated_at).toLocaleString()}
                </p>
              </div>

              <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
                {[
                  ['Emails Sent', m.emails_sent ?? 0],
                  ['Human Replies', m.genuine_human_replies ?? 0],
                  ['Human Reply Rate', `${m.human_reply_rate_pct ?? 0}%`],
                  ['Noise Filtered', m.automated_noise_filtered ?? 0],
                ].map(([label, val]) => (
                  <div key={label} className="rounded-2xl border border-slate-200 bg-slate-50 p-4 text-center">
                    <div className="text-[11px] font-semibold text-slate-500">{label}</div>
                    <div className="text-2xl font-extrabold text-[#062056] mt-1">{val}</div>
                  </div>
                ))}
              </div>

              <div className="rounded-xl border border-slate-200 bg-slate-50 px-4 py-3 text-xs text-slate-600 flex items-center gap-2">
                <RiShieldCheckLine className="text-lg text-emerald-600 shrink-0" />
                <span>{data.privacy_note} Bounces detected: <strong>{m.bounces_detected ?? 0}</strong>.</span>
              </div>

              <div className="rounded-2xl bg-[#062056] text-white p-5 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
                <div>
                  <div className="text-sm font-extrabold">{data.attribution?.label || 'Deliverability report by sellGym'}</div>
                  <div className="text-xs text-slate-300 mt-0.5">Run safe, auto-stopping client follow-ups with clean reply tracking.</div>
                </div>
                <a
                  href={data.attribution?.url || 'https://www.sellgym.in/'}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-[#84F500] text-[#062056] px-4 py-2.5 text-xs font-extrabold hover:bg-[#76dc00] shrink-0 no-underline"
                >
                  Try sellGym Free <RiArrowRightLine />
                </a>
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
