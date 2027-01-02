import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  RiGiftLine,
  RiFileCopyLine,
  RiCheckLine,
  RiShareForwardLine,
  RiShieldCheckLine,
  RiAwardLine,
  RiDeleteBinLine,
  RiExternalLinkLine,
  RiSparkling2Line,
} from 'react-icons/ri';
import { api } from '../api';

export default function Referrals() {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [copied, setCopied] = useState('');
  const [paypalEmail, setPaypalEmail] = useState('');
  const [saving, setSaving] = useState(false);
  const [selectedCampaignId, setSelectedCampaignId] = useState('');
  const [reportBusy, setReportBusy] = useState(false);
  const [notice, setNotice] = useState('');

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const res = await api.get('/referrals/me');
      setData(res);
      setPaypalEmail(res?.paypal_payout_email || '');
      if (res?.campaigns?.length && !selectedCampaignId) {
        setSelectedCampaignId(String(res.campaigns[0].id));
      }
    } catch (err) {
      setError(err?.message || 'Could not load referral settings.');
    } finally {
      setLoading(false);
    }
  }, [selectedCampaignId]);

  useEffect(() => {
    load();
  }, [load]);

  const copy = (key, text) => {
    navigator.clipboard?.writeText(text).then(() => {
      setCopied(key);
      setTimeout(() => setCopied(''), 1800);
    }).catch(() => {});
  };

  const togglePoweredBy = async () => {
    if (!data) return;
    setSaving(true);
    try {
      const next = !data.show_powered_by;
      await api.patch('/referrals/settings', { show_powered_by: next });
      setData((d) => ({ ...d, show_powered_by: next }));
      setNotice(next ? 'Footer attribution enabled.' : 'Footer attribution hidden.');
    } catch (err) {
      setError(err?.message || 'Failed to update footer setting.');
    } finally {
      setSaving(false);
    }
  };

  const savePaypalEmail = async (e) => {
    e.preventDefault();
    setSaving(true);
    setNotice('');
    try {
      await api.patch('/referrals/settings', { paypal_payout_email: paypalEmail.trim() });
      setNotice('PayPal payout email saved.');
    } catch (err) {
      setError(err?.message || 'Could not save PayPal payout email.');
    } finally {
      setSaving(false);
    }
  };

  const createReport = async () => {
    if (!selectedCampaignId) return;
    setReportBusy(true);
    setError('');
    try {
      await api.post(`/referrals/campaigns/${selectedCampaignId}/share-report`, {});
      setNotice('Shareable client report link created (zero lead PII exposed).');
      await load();
    } catch (err) {
      setError(err?.message || 'Could not create shareable report.');
    } finally {
      setReportBusy(false);
    }
  };

  const revokeReport = async (id) => {
    try {
      await api.del(`/referrals/share-reports/${id}`);
      await load();
    } catch (err) {
      setError(err?.message || 'Could not revoke report.');
    }
  };

  if (loading && !data) {
    return (
      <div className="flex-1 flex items-center justify-center p-10 text-sm text-slate-500">
        Loading your Refer &amp; Earn hub…
      </div>
    );
  }

  const stats = data?.stats || {};
  const win = data?.win_moment || {};
  const inviteUrl = data?.invite_url || '';
  const liShare = `https://www.linkedin.com/sharing/share-offsite/?url=${encodeURIComponent(inviteUrl)}`;
  const waShare = `https://wa.me/?text=${encodeURIComponent(`Try sellGym free for 14 days (safe follow-ups & auto-stop on reply): ${inviteUrl}`)}`;

  return (
    <div className="min-h-0 flex-1 overflow-y-auto overflow-x-hidden w-full">
      <div className="max-w-6xl mx-auto p-4 sm:p-6 lg:p-8 pb-24 space-y-6">
        {/* Hero */}
        <div className="rounded-2xl bg-gradient-to-r from-[#062056] via-[#0B2F70] to-[#0A2558] text-white p-6 shadow-sm flex flex-col md:flex-row md:items-center md:justify-between gap-4">
          <div className="space-y-1.5">
            <div className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-white/15 text-[#84F500] text-xs font-bold">
              <RiGiftLine /> Give 1 Month · Get 1 Month
            </div>
            <h1 className="text-2xl sm:text-3xl font-extrabold tracking-tight">Refer, Share &amp; Earn</h1>
            <p className="text-xs sm:text-sm text-slate-200 max-w-2xl">
              Invite a founder or agency to sellGym. When they become a paying customer, you earn <strong>+30 free days</strong> on your plan — refer 3 paying clients to cover Agency ($49/mo).
            </p>
          </div>
          <div className="rounded-2xl bg-white/10 border border-white/15 px-4 py-3 text-center shrink-0">
            <div className="text-[11px] uppercase tracking-wider text-slate-300 font-semibold">Your Code</div>
            <div className="font-mono text-xl font-extrabold text-[#84F500] mt-0.5">{data?.code || '—'}</div>
          </div>
        </div>

        {error && <div className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-xs font-semibold text-rose-800">{error}</div>}
        {notice && <div className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-xs font-semibold text-emerald-800">{notice}</div>}

        {/* KPI Cards */}
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
          {[
            ['Invited Signups', stats.invited || 0],
            ['Paid Referrals', stats.qualified_paid || 0],
            ['Free Months Earned', stats.free_months_earned || 0],
            ['Agency Unlock (of 3)', `${stats.agency_unlock_progress || 0} / 3`],
          ].map(([label, val]) => (
            <div key={label} className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
              <div className="text-xs font-semibold text-slate-500">{label}</div>
              <div className="text-2xl font-extrabold text-[#062056] mt-1">{val}</div>
            </div>
          ))}
        </div>

        {/* Invite Link + Share Buttons */}
        <div className="rounded-2xl border border-slate-200 bg-white p-5 sm:p-6 shadow-sm space-y-4">
          <h2 className="text-base font-extrabold text-[#062056]">Your Personal Invite Link</h2>
          <div className="flex flex-col sm:flex-row gap-2.5">
            <input readOnly value={inviteUrl} className="flex-1 rounded-xl border border-slate-300 bg-slate-50 px-3.5 py-2.5 text-sm font-mono text-slate-700" />
            <button type="button" onClick={() => copy('invite', inviteUrl)} className="inline-flex items-center justify-center gap-1.5 rounded-xl bg-[#062056] text-white px-5 py-2.5 text-sm font-bold hover:bg-[#0B2F70]">
              {copied === 'invite' ? <RiCheckLine /> : <RiFileCopyLine />}
              {copied === 'invite' ? 'Copied' : 'Copy Link'}
            </button>
          </div>
          <div className="flex flex-wrap gap-2.5">
            <a href={liShare} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-slate-50 px-4 py-2 text-xs font-bold text-[#062056] hover:bg-slate-100 no-underline">
              <RiShareForwardLine /> Share on LinkedIn
            </a>
            <a href={waShare} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1.5 rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-2 text-xs font-bold text-emerald-900 hover:bg-emerald-100 no-underline">
              <RiShareForwardLine /> Share on WhatsApp
            </a>
            <Link to="/domain-check" className="inline-flex items-center gap-1.5 rounded-xl border border-lime-300 bg-lime-50 px-4 py-2 text-xs font-bold text-[#062056] hover:bg-lime-100 no-underline">
              <RiShieldCheckLine /> Get Free Domain Badge
            </Link>
          </div>
        </div>

        {/* Two-column: Viral Footer Toggle + Win Moment */}
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
          <div className="rounded-2xl border border-slate-200 bg-white p-5 sm:p-6 shadow-sm space-y-4">
            <div className="flex items-start justify-between gap-4">
              <div>
                <h2 className="text-base font-extrabold text-[#062056]">Passive Footer Badge</h2>
                <p className="text-xs text-slate-600 mt-1">
                  Adds a subtle referral link under the visible Unsubscribe link on outbound emails. Paid plans can toggle this anytime.
                </p>
              </div>
              <button
                type="button"
                disabled={saving}
                onClick={togglePoweredBy}
                className={`relative inline-flex h-7 w-12 shrink-0 items-center rounded-full transition ${data?.show_powered_by ? 'bg-[#062056]' : 'bg-slate-300'}`}
                aria-label="Toggle Sent safely with sellGym footer"
              >
                <span className={`inline-block h-5 w-5 transform rounded-full bg-white transition ${data?.show_powered_by ? 'translate-x-6' : 'translate-x-1'}`} />
              </button>
            </div>
            <div className="rounded-xl border border-slate-200 bg-slate-50 px-4 py-3 text-center text-[11px] text-slate-500">
              Don&apos;t want to receive future emails from us? <span className="underline">Unsubscribe</span>
              {data?.show_powered_by && (
                <span>
                  {' · '}Sent safely with <strong className="text-[#062056]">sellGym</strong>
                </span>
              )}
            </div>
          </div>

          <div className="rounded-2xl border border-slate-200 bg-white p-5 sm:p-6 shadow-sm space-y-3">
            <div className="flex items-center gap-2">
              <RiSparkling2Line className="text-lg text-[#062056]" />
              <h2 className="text-base font-extrabold text-[#062056]">Share Your Win (Zero PII)</h2>
            </div>
            <p className="text-xs text-slate-600">
              Real totals from your account: <strong>{win.total_sent || 0}</strong> sent · <strong>{win.genuine_human_replies || 0}</strong> genuine human replies.
            </p>
            <textarea readOnly rows={3} value={win.share_text || ''} className="w-full rounded-xl border border-slate-200 bg-slate-50 p-3 text-xs text-slate-700" />
            <button type="button" onClick={() => copy('win', win.share_text || '')} className="inline-flex items-center gap-1.5 rounded-xl bg-[#84F500] text-[#062056] px-4 py-2 text-xs font-extrabold hover:bg-[#76dc00]">
              {copied === 'win' ? <RiCheckLine /> : <RiFileCopyLine />}
              {copied === 'win' ? 'Copied Post!' : 'Copy Shareable Post'}
            </button>
          </div>
        </div>

        {/* Shareable Client/Agency Report Links */}
        <div className="rounded-2xl border border-slate-200 bg-white p-5 sm:p-6 shadow-sm space-y-4">
          <div>
            <h2 className="text-base font-extrabold text-[#062056]">Client-Safe Shareable Campaign Reports</h2>
            <p className="text-xs text-slate-600 mt-1">
              Share a read-only deliverability &amp; reply summary link with your clients. Exposes aggregate totals only — zero contact names, emails, or replies.
            </p>
          </div>
          <div className="flex flex-col sm:flex-row gap-2.5">
            <select value={selectedCampaignId} onChange={(e) => setSelectedCampaignId(e.target.value)} className="flex-1 rounded-xl border border-slate-300 bg-white px-3.5 py-2.5 text-sm">
              {(data?.campaigns || []).length === 0 ? (
                <option value="">No campaigns yet</option>
              ) : (
                data.campaigns.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)
              )}
            </select>
            <button type="button" disabled={reportBusy || !selectedCampaignId} onClick={createReport} className="rounded-xl bg-[#062056] disabled:opacity-50 text-white px-5 py-2.5 text-sm font-bold hover:bg-[#0B2F70]">
              {reportBusy ? 'Creating…' : 'Create Read-Only Link'}
            </button>
          </div>
          {(data?.shared_reports || []).length > 0 && (
            <div className="space-y-2 pt-1">
              {data.shared_reports.map((r) => (
                <div key={r.id} className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-200 bg-slate-50 px-3.5 py-2.5 text-xs">
                  <div className="min-w-0">
                    <div className="font-bold text-[#062056] truncate">{r.title}</div>
                    <a href={r.share_url} target="_blank" rel="noopener noreferrer" className="font-mono text-[11px] text-slate-600 hover:underline inline-flex items-center gap-1">
                      {r.share_url} <RiExternalLinkLine />
                    </a>
                  </div>
                  <div className="flex items-center gap-2">
                    <button type="button" onClick={() => copy(`rep-${r.id}`, r.share_url)} className="rounded-lg border border-slate-300 bg-white px-2.5 py-1 font-bold text-slate-700 hover:bg-slate-100">
                      {copied === `rep-${r.id}` ? 'Copied' : 'Copy'}
                    </button>
                    <button type="button" onClick={() => revokeReport(r.id)} className="rounded-lg border border-rose-200 bg-rose-50 p-1.5 text-rose-700 hover:bg-rose-100" title="Revoke link">
                      <RiDeleteBinLine />
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* Founding Partner Program */}
        <div className="rounded-2xl border border-slate-200 bg-white p-5 sm:p-6 shadow-sm space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <RiAwardLine className="text-xl text-[#062056]" />
              <h2 className="text-base font-extrabold text-[#062056]">Founding Partner Tier (20% Recurring via PayPal)</h2>
            </div>
            <span className={`rounded-full px-3 py-1 text-[11px] font-bold ${data?.is_partner ? 'bg-emerald-100 text-emerald-800' : 'bg-slate-100 text-slate-600'}`}>
              {data?.is_partner ? `Active Partner · ${data.partner_commission_pct}%` : 'Open to First 25 Partners'}
            </span>
          </div>
          <p className="text-xs text-slate-600 leading-relaxed">
            Partners receive a <strong>{data?.partner_commission_pct || 20}% recurring monthly commission</strong> on every active paid customer they refer (settled manually via PayPal after 30 days to prevent refund clawbacks). Save your PayPal payout email below or reach out via <Link to="/support" className="text-[#062056] font-bold underline">Support &amp; Feedback</Link> to apply.
          </p>
          <form onSubmit={savePaypalEmail} className="flex flex-col sm:flex-row gap-2.5">
            <input type="email" value={paypalEmail} onChange={(e) => setPaypalEmail(e.target.value)} placeholder="Your PayPal payout email (e.g. you@company.com)" className="flex-1 rounded-xl border border-slate-300 px-3.5 py-2.5 text-sm" />
            <button type="submit" disabled={saving} className="rounded-xl bg-[#062056] text-white px-5 py-2.5 text-sm font-bold hover:bg-[#0B2F70]">
              Save Payout Email
            </button>
          </form>
        </div>

        {/* Referral History */}
        <div className="rounded-2xl border border-slate-200 bg-white overflow-hidden shadow-sm">
          <div className="px-5 py-3.5 border-b border-slate-200 font-bold text-sm text-[#062056]">Referred Signups</div>
          {(data?.referrals || []).length === 0 ? (
            <div className="px-5 py-8 text-center text-xs text-slate-500">No referrals yet — share your invite link above to earn your first free month!</div>
          ) : (
            <div className="divide-y divide-slate-100">
              {data.referrals.map((r) => (
                <div key={r.id} className="px-5 py-3 flex flex-wrap items-center justify-between gap-2 text-xs">
                  <span className="font-mono text-slate-700">{r.referred_email_masked}</span>
                  <span className={`rounded-full px-2.5 py-0.5 font-bold uppercase text-[10px] ${r.status === 'rewarded' ? 'bg-emerald-100 text-emerald-800' : 'bg-slate-100 text-slate-700'}`}>
                    {r.status}
                  </span>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
