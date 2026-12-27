import { useCallback, useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  RiSearchLine,
  RiUserSettingsLine,
  RiArrowLeftSLine,
  RiArrowRightSLine,
  RiArrowUpDownLine,
} from 'react-icons/ri';
import { api } from '../api';
import { useAuth } from '../context/AuthContext';

function formatDate(iso) {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '—';
  return d.toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' });
}

function formatDateTime(iso) {
  if (!iso) return 'Never';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '—';
  return d.toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
}

function GmailHealthPill({ severity, label, count }) {
  if (count === 0) {
    return <span className="text-xs text-slate-400">0 connected</span>;
  }
  const cls =
    severity === 'error'
      ? 'bg-red-100 text-red-700 border-red-200'
      : severity === 'warning'
        ? 'bg-amber-100 text-amber-800 border-amber-200'
        : 'bg-emerald-100 text-emerald-700 border-emerald-200';
  return (
    <span className={`inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-semibold ${cls}`}>
      <span>{count}</span>
      <span>·</span>
      <span>{label}</span>
    </span>
  );
}

export default function AdminCustomers() {
  const { user } = useAuth();
  const navigate = useNavigate();

  const [search, setSearch] = useState('');
  const [subscription, setSubscription] = useState('all');
  const [statusFilter, setStatusFilter] = useState('all');
  const [stageFilter, setStageFilter] = useState('all');
  const [registeredFrom, setRegisteredFrom] = useState('');
  const [registeredTo, setRegisteredTo] = useState('');
  const [sortDir, setSortDir] = useState('desc');
  const [page, setPage] = useState(1);

  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const loadCustomers = useCallback(async () => {
    setLoading(true);
    try {
      const params = new URLSearchParams({
        search,
        subscription,
        status: statusFilter,
        stage: stageFilter,
        registered_from: registeredFrom,
        registered_to: registeredTo,
        sort_by: 'last_login_at',
        sort_dir: sortDir,
        page: String(page),
        page_size: '20',
      });
      const res = await api.get(`/admin/customers?${params.toString()}`);
      setData(res);
      setError('');
    } catch (e) {
      setError(e.message || 'Failed to load customers');
    } finally {
      setLoading(false);
    }
  }, [search, subscription, statusFilter, stageFilter, registeredFrom, registeredTo, sortDir, page]);

  useEffect(() => {
    const t = setTimeout(loadCustomers, 180);
    return () => clearTimeout(t);
  }, [loadCustomers]);

  if (user && !user.is_super_admin && !user.is_admin) {
    return (
      <div className="p-8 max-w-xl mx-auto text-center">
        <h1 className="text-xl font-bold text-[#062056]">Admin Access Required</h1>
      </div>
    );
  }

  const summary = data?.summary || {};
  const items = data?.items || [];
  const totalPages = data?.total_pages || 1;

  return (
    <div className="min-h-0 flex-1 overflow-y-auto p-8 max-w-7xl mx-auto w-full space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <div className="flex items-center gap-2">
            <RiUserSettingsLine className="text-2xl text-[#062056]" />
            <h1 className="text-2xl font-bold text-[#062056]">Customer Management</h1>
          </div>
          <p className="text-sm text-slate-600 mt-1">
            Inspect customer accounts, login activity, subscriptions, payments, campaigns, and Gmail OAuth health.
          </p>
        </div>
        <button
          type="button"
          onClick={() => {
            setSortDir((d) => (d === 'desc' ? 'asc' : 'desc'));
            setPage(1);
          }}
          className="inline-flex items-center gap-1.5 rounded-xl border border-slate-200 bg-white px-3.5 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50 shadow-sm"
        >
          <RiArrowUpDownLine />
          <span>Last Login: {sortDir === 'desc' ? 'Newest First' : 'Oldest First'}</span>
        </button>
      </div>

      {/* Summary Cards */}
      <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3">
        {[
          { label: 'Total Customers', value: summary.total_customers ?? 0 },
          { label: 'Active Accounts', value: summary.active_accounts ?? 0 },
          { label: 'Free Trials', value: summary.trial_customers ?? 0 },
          { label: 'Paid Plans', value: summary.paid_customers ?? 0 },
          { label: 'Expired', value: summary.expired_customers ?? 0 },
          { label: 'Gmail OAuth Errors', value: summary.gmail_issues_customers ?? 0, warn: (summary.gmail_issues_customers ?? 0) > 0 },
        ].map((card) => (
          <div
            key={card.label}
            className={`rounded-2xl border p-4 bg-white shadow-sm ${
              card.warn ? 'border-red-200 bg-red-50/40' : 'border-slate-200'
            }`}
          >
            <div className="text-[11px] font-semibold text-slate-500">{card.label}</div>
            <div className={`mt-1 text-xl font-extrabold ${card.warn ? 'text-red-600' : 'text-[#062056]'}`}>
              {loading && !data ? '—' : card.value}
            </div>
          </div>
        ))}
      </div>

      {/* Search & Filters */}
      <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm flex flex-wrap items-end gap-3">
        <div className="flex-1 min-w-[220px]">
          <label className="block text-[11px] font-semibold text-slate-500 mb-1">Search customer</label>
          <div className="relative">
            <RiSearchLine className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
            <input
              type="text"
              value={search}
              onChange={(e) => {
                setSearch(e.target.value);
                setPage(1);
              }}
              placeholder="Name, email, username, or ID…"
              className="w-full pl-9 pr-3 py-2 text-xs border border-slate-200 rounded-xl focus:outline-none focus:ring-2 focus:ring-[#062056]/20"
            />
          </div>
        </div>

        <div>
          <label className="block text-[11px] font-semibold text-slate-500 mb-1">Subscription</label>
          <select
            value={subscription}
            onChange={(e) => {
              setSubscription(e.target.value);
              setPage(1);
            }}
            className="px-3 py-2 text-xs border border-slate-200 rounded-xl bg-white"
          >
            <option value="all">All Subscriptions</option>
            <option value="trial">Trial</option>
            <option value="solo_monthly">Solo Monthly</option>
            <option value="solo_yearly">Solo Yearly</option>
            <option value="agency_monthly">Agency Monthly</option>
            <option value="agency_yearly">Agency Yearly</option>
            <option value="monthly">Legacy Pro Monthly</option>
            <option value="yearly">Legacy Pro Yearly</option>
            <option value="expired">Expired</option>
            <option value="admin_unlimited">Admin Unlimited</option>
          </select>
        </div>

        <div>
          <label className="block text-[11px] font-semibold text-slate-500 mb-1">Status</label>
          <select
            value={statusFilter}
            onChange={(e) => {
              setStatusFilter(e.target.value);
              setPage(1);
            }}
            className="px-3 py-2 text-xs border border-slate-200 rounded-xl bg-white"
          >
            <option value="all">All Statuses</option>
            <option value="active">Active</option>
            <option value="inactive">Suspended / Inactive</option>
          </select>
        </div>

        <div>
          <label className="block text-[11px] font-semibold text-slate-500 mb-1">Stage</label>
          <select
            value={stageFilter}
            onChange={(e) => {
              setStageFilter(e.target.value);
              setPage(1);
            }}
            className="px-3 py-2 text-xs border border-slate-200 rounded-xl bg-white"
          >
            <option value="all">Trial / Paid / Expired</option>
            <option value="trial">Trial Only</option>
            <option value="paid">Paid Only</option>
            <option value="expired">Expired Only</option>
          </select>
        </div>

        <div>
          <label className="block text-[11px] font-semibold text-slate-500 mb-1">Registered From</label>
          <input
            type="date"
            value={registeredFrom}
            onChange={(e) => {
              setRegisteredFrom(e.target.value);
              setPage(1);
            }}
            className="px-2.5 py-1.5 text-xs border border-slate-200 rounded-xl bg-white"
          />
        </div>

        <div>
          <label className="block text-[11px] font-semibold text-slate-500 mb-1">Registered To</label>
          <input
            type="date"
            value={registeredTo}
            onChange={(e) => {
              setRegisteredTo(e.target.value);
              setPage(1);
            }}
            className="px-2.5 py-1.5 text-xs border border-slate-200 rounded-xl bg-white"
          />
        </div>
      </div>

      {error && (
        <div className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-xs text-red-800">{error}</div>
      )}

      {/* Customer Directory Table */}
      <div className="rounded-2xl border border-slate-200 bg-white shadow-sm overflow-hidden">
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="bg-slate-50 text-slate-600 uppercase tracking-wider border-b border-slate-200">
              <tr>
                <th className="px-4 py-3 font-semibold">ID</th>
                <th className="px-4 py-3 font-semibold">Customer</th>
                <th className="px-4 py-3 font-semibold">Registered</th>
                <th className="px-4 py-3 font-semibold">Last Login</th>
                <th className="px-4 py-3 font-semibold">Account</th>
                <th className="px-4 py-3 font-semibold">Subscription / Trial</th>
                <th className="px-4 py-3 font-semibold">Period</th>
                <th className="px-4 py-3 font-semibold">Payments</th>
                <th className="px-4 py-3 font-semibold">Campaigns</th>
                <th className="px-4 py-3 font-semibold">Gmail Health</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {items.map((c) => (
                <tr
                  key={c.id}
                  onClick={() => navigate(`/admin/customers/${c.id}`)}
                  className="hover:bg-slate-50/90 cursor-pointer transition-colors"
                >
                  <td className="px-4 py-3.5 font-mono text-slate-500">#{c.id}</td>
                  <td className="px-4 py-3.5">
                    <div className="font-semibold text-[#062056]">{c.full_name || c.username}</div>
                    <div className="text-[11px] text-slate-500">{c.email}</div>
                  </td>
                  <td className="px-4 py-3.5 text-slate-600 whitespace-nowrap">{formatDate(c.created_at)}</td>
                  <td className="px-4 py-3.5 text-slate-600 whitespace-nowrap">{formatDateTime(c.last_login_at)}</td>
                  <td className="px-4 py-3.5">
                    <span
                      className={`inline-flex items-center px-2 py-0.5 rounded-full text-[11px] font-semibold ${
                        c.is_active ? 'bg-emerald-100 text-emerald-700' : 'bg-red-100 text-red-700'
                      }`}
                    >
                      {c.is_active ? 'Active' : 'Suspended'}
                    </span>
                  </td>
                  <td className="px-4 py-3.5">
                    <div className="font-semibold text-slate-800">{c.plan_name}</div>
                    <div className="text-[11px] text-slate-500 capitalize">Trial: {c.trial_status}</div>
                  </td>
                  <td className="px-4 py-3.5 text-[11px] text-slate-600 whitespace-nowrap">
                    <div>Start: {formatDate(c.plan_started_at)}</div>
                    <div>Exp: {c.plan_expires_at ? formatDate(c.plan_expires_at) : 'Never'}</div>
                  </td>
                  <td className="px-4 py-3.5 font-semibold text-slate-800 whitespace-nowrap">
                    <div>{c.total_payments_display}</div>
                    <div className="text-[11px] font-normal text-slate-500">{c.payments_count} tx</div>
                  </td>
                  <td className="px-4 py-3.5 text-slate-700 font-semibold">{c.total_campaigns}</td>
                  <td className="px-4 py-3.5">
                    <GmailHealthPill
                      severity={c.gmail_health_severity}
                      label={c.gmail_health_label}
                      count={c.connected_gmail_count}
                    />
                  </td>
                </tr>
              ))}
              {!loading && items.length === 0 && (
                <tr>
                  <td colSpan={10} className="px-6 py-10 text-center text-slate-500">
                    No customers matched the selected filters.
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>

        {/* Pagination */}
        <div className="px-5 py-3 border-t border-slate-100 flex items-center justify-between text-xs text-slate-600">
          <span>
            Showing page {data?.page || page} of {totalPages} ({data?.total ?? 0} total)
          </span>
          <div className="flex items-center gap-2">
            <button
              type="button"
              disabled={page <= 1}
              onClick={() => setPage((p) => Math.max(1, p - 1))}
              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-slate-200 bg-white disabled:opacity-40"
            >
              <RiArrowLeftSLine /> Prev
            </button>
            <button
              type="button"
              disabled={page >= totalPages}
              onClick={() => setPage((p) => p + 1)}
              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-slate-200 bg-white disabled:opacity-40"
            >
              Next <RiArrowRightSLine />
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
