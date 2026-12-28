import { useCallback, useEffect, useState } from 'react';
import {
  RiShieldCheckLine,
  RiPlayLine,
  RiRefreshLine,
  RiAlertLine,
  RiCloseCircleLine,
} from 'react-icons/ri';
import { api } from '../api';

export default function CampaignEmailHealthPanel({ campaignId }) {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [auditing, setAuditing] = useState(false);
  const [error, setError] = useState('');

  const loadHealth = useCallback(async () => {
    if (!campaignId) return;
    try {
      const res = await api.get(`/email-health/campaigns/${campaignId}`);
      setData(res);
      setError('');
    } catch (err) {
      setError(err?.message || 'Could not load campaign email health');
    } finally {
      setLoading(false);
    }
  }, [campaignId]);

  useEffect(() => {
    loadHealth();
  }, [loadHealth]);

  const auditRunning =
    data?.latest_audit?.status === 'queued' || data?.latest_audit?.status === 'running';

  useEffect(() => {
    if (!auditRunning) return undefined;
    const id = setInterval(loadHealth, 2500);
    return () => clearInterval(id);
  }, [auditRunning, loadHealth]);

  const handleRunAudit = async () => {
    setAuditing(true);
    setError('');
    try {
      await api.post(`/email-health/campaigns/${campaignId}/audit`, {
        batch_size: 100,
        run_sync: false,
      });
      await loadHealth();
    } catch (err) {
      setError(err?.message || 'Failed to start email health audit');
    } finally {
      setAuditing(false);
    }
  };

  if (loading) {
    return (
      <div className="bg-white rounded-xl border border-slate-200 p-4 text-xs text-slate-500">
        Loading campaign Email Health...
      </div>
    );
  }

  const c = data?.counts || {};
  const score = data?.health_score;
  const flagged = data?.flagged_prospects || [];
  const inboxes = data?.inbox_performance || [];

  return (
    <div className="bg-white rounded-xl border border-slate-200 p-4 sm:p-5 shadow-sm space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <RiShieldCheckLine size={18} className="text-[#062056]" />
          <div>
            <h3 className="text-sm font-semibold text-slate-900">Campaign Email Health</h3>
            <p className="text-[11px] text-slate-500">
              Read-only audit preserving all sent messages, history &amp; analytics.
              {score?.score !== null && score?.score !== undefined && ` · Score: ${score.score}/100 (${score.label})`}
            </p>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={loadHealth}
            className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-slate-200 text-xs font-medium text-slate-600 hover:bg-slate-50"
          >
            <RiRefreshLine size={13} /> Refresh
          </button>
          <button
            type="button"
            onClick={handleRunAudit}
            disabled={auditing || auditRunning}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-[#062056] hover:bg-[#0B2F70] text-white text-xs font-semibold disabled:opacity-60"
          >
            <RiPlayLine size={13} />
            {auditRunning ? 'Audit Running...' : auditing ? 'Starting...' : 'Audit Prospects'}
          </button>
        </div>
      </div>

      {error && (
        <div className="text-xs text-rose-700 bg-rose-50 border border-rose-200 rounded-lg px-3 py-2">
          {error}
        </div>
      )}

      <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-2.5 text-xs">
        {[
          ['Total Prospects', c.total ?? 0, 'text-slate-900'],
          ['Eligible', c.eligible ?? 0, 'text-emerald-700'],
          ['Risky', c.risky ?? 0, 'text-amber-700'],
          ['Blocked', c.blocked ?? 0, 'text-rose-700'],
          ['Unknown', c.unknown ?? 0, 'text-slate-600'],
          ['Already Contacted', c.already_contacted ?? 0, 'text-sky-700'],
          ['Hard-Bounced', c.hard_bounced ?? 0, 'text-rose-700'],
          ['Suppressed', c.suppressed ?? 0, 'text-rose-700'],
          ['Unsubscribed', c.unsubscribed ?? 0, 'text-slate-700'],
          ['Pending Audit', c.pending_validation ?? 0, 'text-amber-700'],
        ].map(([label, val, cls]) => (
          <div key={label} className="p-2.5 rounded-lg bg-slate-50 border border-slate-100">
            <div className={`text-lg font-bold tabular-nums ${cls}`}>{val}</div>
            <div className="text-[11px] text-slate-500">{label}</div>
          </div>
        ))}
      </div>

      {inboxes.length > 0 && (
        <div className="space-y-2 pt-2 border-t border-slate-100">
          <div className="text-xs font-semibold text-slate-700">Sender Inbox Performance (This Campaign)</div>
          <div className="overflow-x-auto">
            <table className="min-w-[500px] w-full text-xs">
              <thead className="bg-slate-50 text-slate-600">
                <tr>
                  <th className="p-2">Sender Inbox</th>
                  <th className="p-2 text-right">Sends</th>
                  <th className="p-2 text-right">Failures</th>
                  <th className="p-2">Health</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {inboxes.map((row, idx) => (
                  <tr key={`${row.inbox_id}-${idx}`}>
                    <td className="p-2 font-mono">{row.inbox_email}</td>
                    <td className="p-2 text-right tabular-nums">{row.sends}</td>
                    <td className="p-2 text-right tabular-nums">{row.failures}</td>
                    <td className="p-2 font-semibold">{row.health}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {flagged.length > 0 && (
        <div className="space-y-2 pt-2 border-t border-slate-100">
          <div className="text-xs font-semibold text-slate-700">Flagged Prospects ({flagged.length})</div>
          <div className="max-h-56 overflow-y-auto space-y-1.5 pr-1">
            {flagged.slice(0, 50).map((f) => (
              <div key={`${f.lead_id}-${f.email}`} className="flex flex-wrap items-center justify-between gap-2 p-2 rounded-lg bg-slate-50 border border-slate-100 text-xs">
                <div className="min-w-0">
                  <span className="font-mono font-semibold text-slate-900">{f.email}</span>
                  <span className="ml-2 text-slate-500">{f.status}</span>
                  {f.reason && <div className="text-[11px] text-slate-500">{f.reason}</div>}
                </div>
                <span className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] font-semibold uppercase ${
                  f.send_eligibility === 'blocked'
                    ? 'bg-rose-100 text-rose-800'
                    : 'bg-amber-100 text-amber-800'
                }`}>
                  {f.send_eligibility === 'blocked' ? <RiCloseCircleLine size={11} /> : <RiAlertLine size={11} />}
                  {f.send_eligibility}
                </span>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
