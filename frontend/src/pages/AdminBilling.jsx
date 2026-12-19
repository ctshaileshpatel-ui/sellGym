import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import {
  RiMoneyDollarCircleLine,
  RiRefreshLine,
  RiSearchLine,
  RiQrCodeLine,
  RiFilePdfLine,
  RiShieldCheckLine,
} from 'react-icons/ri';
import { api } from '../api';
import { useAuth } from '../context/AuthContext';
import { useNotify } from '../context/NotificationContext';

function formatDate(iso) {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '—';
  return d.toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' });
}

function ReminderDot({ sent, label }) {
  return (
    <span
      title={`${label}: ${sent ? 'Sent' : 'Not sent yet'}`}
      className={`inline-flex items-center px-2 py-0.5 rounded-md text-[10px] font-bold border ${
        sent
          ? 'bg-emerald-100 text-emerald-800 border-emerald-200'
          : 'bg-slate-50 text-slate-400 border-slate-200'
      }`}
    >
      {label}
    </span>
  );
}

export default function AdminBilling() {
  const { user } = useAuth();
  const notify = useNotify();
  const [search, setSearch] = useState('');
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [sweeping, setSweeping] = useState(false);
  const [error, setError] = useState('');

  const loadOverview = useCallback(async (queryText = '') => {
    try {
      const qs = queryText ? `?search=${encodeURIComponent(queryText)}` : '';
      const res = await api.get(`/admin/billing/overview${qs}`);
      setData(res);
      setError('');
    } catch (e) {
      setError(e.message || 'Unable to load revenue overview');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    const t = setTimeout(() => {
      loadOverview(search);
    }, 200);
    return () => clearTimeout(t);
  }, [search, loadOverview]);

  const runLifecycleSweep = async () => {
    if (sweeping) return;
    setSweeping(true);
    try {
      const res = await api.post('/admin/billing/run-lifecycle', {});
      notify({
        type: 'success',
        message: `Lifecycle sweep finished: ${res.paused_users || 0} expired, ${res.reminders_sent || 0} reminder(s) sent.`,
      });
      await loadOverview(search);
    } catch (e) {
      notify({ type: 'error', message: e.message || 'Sweep failed' });
    } finally {
      setSweeping(false);
    }
  };

  if (user && !user.is_super_admin && !user.is_admin && !user.is_billing_admin) {
    return (
      <div className="p-8 max-w-xl mx-auto text-center space-y-3">
        <h1 className="text-xl font-bold text-[#062056]">Admin Access Required</h1>
        <p className="text-sm text-slate-600">
          This revenue dashboard is restricted to the founder administrator account.
        </p>
      </div>
    );
  }

  const kpis = data?.kpis || {};
  const renewals = data?.upcoming_renewals || [];
  const ledger = data?.payments_ledger || [];

  return (
    <div className="min-h-0 flex-1 overflow-y-auto p-8 max-w-7xl mx-auto w-full space-y-8">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <div className="flex items-center gap-2">
            <h1 className="text-2xl font-bold text-[#062056]">Founder Revenue Dashboard</h1>
            <span className="inline-flex items-center gap-1 rounded-full bg-[#062056] px-2.5 py-0.5 text-[11px] font-bold text-[#84F500]">
              <RiShieldCheckLine />
              USD Ledger
            </span>
          </div>
          <p className="text-sm text-slate-600 mt-1">
            Live MRR/revenue tracking, 15-day renewal pipeline, and verified receipt ledger.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <div className="relative">
            <RiSearchLine className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search user email, plan, receipt…"
              className="pl-9 pr-3 py-2 text-xs border border-slate-200 rounded-xl bg-white w-64 focus:outline-none focus:ring-2 focus:ring-[#062056]/20"
            />
          </div>
          <button
            type="button"
            disabled={sweeping}
            onClick={runLifecycleSweep}
            className="inline-flex items-center gap-1.5 rounded-xl bg-[#062056] px-4 py-2 text-xs font-bold text-white hover:bg-[#0B2F70] disabled:opacity-50 shadow-sm"
          >
            <RiRefreshLine className={sweeping ? 'animate-spin' : ''} />
            <span>{sweeping ? 'Running Sweep…' : 'Run Expiry & Reminder Sweep'}</span>
          </button>
        </div>
      </div>

      {error && (
        <div className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-xs text-red-800">
          {error}
        </div>
      )}

      {/* 5 KPI Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-4">
        <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
          <div className="text-xs font-semibold text-slate-500 flex items-center justify-between">
            <span>Revenue This Month</span>
            <RiMoneyDollarCircleLine className="text-base text-[#68C800]" />
          </div>
          <div className="mt-2 text-xl font-extrabold text-[#062056]">
            {loading ? '—' : kpis.revenue_this_month_display || '$0.00 USD'}
          </div>
        </div>

        <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
          <div className="text-xs font-semibold text-slate-500">All-Time USD Revenue</div>
          <div className="mt-2 text-xl font-extrabold text-[#062056]">
            {loading ? '—' : kpis.all_time_revenue_display || '$0.00 USD'}
          </div>
        </div>

        <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
          <div className="text-xs font-semibold text-slate-500">Active Paid Users</div>
          <div className="mt-2 text-2xl font-extrabold text-[#062056]">
            {loading ? '—' : kpis.active_paid_users ?? 0}
          </div>
        </div>

        <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
          <div className="text-xs font-semibold text-slate-500">Active Free Trials</div>
          <div className="mt-2 text-2xl font-extrabold text-[#062056]">
            {loading ? '—' : kpis.active_trials ?? 0}
          </div>
        </div>

        <div className="rounded-2xl border border-slate-200 bg-gradient-to-br from-[#062056] to-[#0B2F70] text-white p-5 shadow-sm">
          <div className="text-xs font-semibold text-[#84F500]">Expiring Next 15 Days</div>
          <div className="mt-2 text-xl font-extrabold">
            {loading ? '—' : `${kpis.expiring_next_15d_count ?? 0} users`}
          </div>
          <div className="text-[11px] text-slate-300 mt-0.5">
            Est. {kpis.expected_renewals_display || '$0.00 USD'}
          </div>
        </div>
      </div>

      {/* Upcoming Renewals & Trials Table */}
      <div className="rounded-2xl border border-slate-200 bg-white shadow-sm overflow-hidden">
        <div className="px-6 py-4 border-b border-slate-200 flex items-center justify-between">
          <h2 className="text-base font-bold text-[#062056]">Workspaces, Trials &amp; Renewal Reminders</h2>
          <span className="text-xs text-slate-500">{renewals.length} workspace(s)</span>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="bg-slate-50 text-slate-600 uppercase tracking-wider">
              <tr>
                <th className="px-6 py-3 font-semibold">User Email</th>
                <th className="px-6 py-3 font-semibold">Current Plan</th>
                <th className="px-6 py-3 font-semibold">Expiry Date</th>
                <th className="px-6 py-3 font-semibold">Days Left</th>
                <th className="px-6 py-3 font-semibold">Reminder Drip</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {renewals.map((row) => (
                <tr key={row.user_id} className="hover:bg-slate-50/70">
                  <td className="px-6 py-3.5 font-medium text-slate-900">{row.email}</td>
                  <td className="px-6 py-3.5">
                    <span
                      className={`px-2 py-0.5 rounded-full text-[11px] font-semibold ${
                        row.is_expired
                          ? 'bg-red-100 text-red-700'
                          : row.plan_tier === 'trial'
                            ? 'bg-lime-100 text-[#062056]'
                            : 'bg-[#062056] text-white'
                      }`}
                    >
                      {row.plan_name}
                    </span>
                  </td>
                  <td className="px-6 py-3.5 text-slate-600">{formatDate(row.plan_expires_at)}</td>
                  <td className="px-6 py-3.5 font-semibold text-slate-900">
                    {row.is_expired ? (
                      <span className="text-red-600">Expired</span>
                    ) : (
                      `${row.days_remaining}d`
                    )}
                  </td>
                  <td className="px-6 py-3.5 space-x-1.5 whitespace-nowrap">
                    <ReminderDot sent={row.reminders?.T_MINUS_15D} label="15d" />
                    <ReminderDot sent={row.reminders?.T_MINUS_7D} label="7d" />
                    <ReminderDot sent={row.reminders?.T_MINUS_3D} label="3d" />
                    <ReminderDot sent={row.reminders?.EXPIRED_DAY_0} label="Exp" />
                  </td>
                </tr>
              ))}
              {!loading && renewals.length === 0 && (
                <tr>
                  <td colSpan={5} className="px-6 py-8 text-center text-slate-500">
                    No matching workspaces found.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* Payments & Receipts Ledger */}
      <div className="rounded-2xl border border-slate-200 bg-white shadow-sm overflow-hidden">
        <div className="px-6 py-4 border-b border-slate-200 flex items-center justify-between">
          <h2 className="text-base font-bold text-[#062056]">Payments &amp; Verified Receipts Ledger</h2>
          <span className="text-xs text-slate-500">{ledger.length} record(s)</span>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="bg-slate-50 text-slate-600 uppercase tracking-wider">
              <tr>
                <th className="px-5 py-3 font-semibold">Receipt #</th>
                <th className="px-5 py-3 font-semibold">Customer</th>
                <th className="px-5 py-3 font-semibold">Plan</th>
                <th className="px-5 py-3 font-semibold">Amount</th>
                <th className="px-5 py-3 font-semibold">Razorpay Payment ID</th>
                <th className="px-5 py-3 font-semibold">Payment</th>
                <th className="px-5 py-3 font-semibold">Verification</th>
                <th className="px-5 py-3 font-semibold">Receipt Date</th>
                <th className="px-5 py-3 font-semibold text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {ledger.map((item) => (
                <tr key={item.id} className="hover:bg-slate-50/70">
                  <td className="px-5 py-3.5 font-mono font-semibold text-[#062056]">
                    {item.receipt_number || '—'}
                  </td>
                  <td className="px-5 py-3.5 font-medium text-slate-900">{item.user_email}</td>
                  <td className="px-5 py-3.5 text-slate-700">{item.plan_name}</td>
                  <td className="px-5 py-3.5 font-bold text-[#062056]">
                    {item.amount_display}
                  </td>
                  <td className="px-5 py-3.5 font-mono text-[11px] text-slate-600">
                    {item.razorpay_payment_id || item.razorpay_order_id}
                  </td>
                  <td className="px-5 py-3.5">
                    <span
                      className={`px-2 py-0.5 rounded-full text-[11px] font-semibold uppercase ${
                        item.status === 'captured'
                          ? 'bg-emerald-100 text-emerald-700'
                          : item.status === 'refunded'
                            ? 'bg-amber-100 text-amber-800'
                            : item.status === 'failed'
                              ? 'bg-red-100 text-red-700'
                              : 'bg-slate-100 text-slate-600'
                      }`}
                    >
                      {item.status}
                    </span>
                  </td>
                  <td className="px-5 py-3.5">
                    <span
                      className={`px-2 py-0.5 rounded-full text-[11px] font-bold uppercase ${
                        item.verification_status === 'VALID'
                          ? 'bg-emerald-50 text-emerald-800 border border-emerald-200'
                          : item.verification_status === 'REFUNDED'
                            ? 'bg-amber-50 text-amber-800 border border-amber-200'
                            : 'bg-slate-50 text-slate-500 border border-slate-200'
                      }`}
                    >
                      {item.verification_status || (item.receipt_number ? 'VALID' : 'UNVERIFIED')}
                    </span>
                  </td>
                  <td className="px-5 py-3.5 text-slate-600 whitespace-nowrap">
                    {formatDate(item.receipt_created_at || item.created_at)}
                  </td>
                  <td className="px-5 py-3.5 text-right space-x-2 whitespace-nowrap">
                    {(item.verify_url || item.verification_token) && (
                      <Link
                        to={item.verify_url || `/verify/receipt/${item.verification_token}`}
                        className="inline-flex items-center gap-1 rounded-md border border-slate-200 px-2.5 py-1 text-[11px] font-semibold text-[#062056] hover:bg-slate-100 no-underline hover:no-underline"
                      >
                        <RiQrCodeLine />
                        View
                      </Link>
                    )}
                    {item.pdf_url && (
                      <a
                        href={item.pdf_url}
                        className="inline-flex items-center gap-1 rounded-md bg-[#062056] px-2.5 py-1 text-[11px] font-semibold text-white hover:bg-[#0B2F70] no-underline hover:no-underline"
                      >
                        <RiFilePdfLine />
                        PDF
                      </a>
                    )}
                  </td>
                </tr>
              ))}
              {!loading && ledger.length === 0 && (
                <tr>
                  <td colSpan={9} className="px-6 py-8 text-center text-slate-500">
                    No payment records yet.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
