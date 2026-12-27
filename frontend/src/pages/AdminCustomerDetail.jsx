import { useCallback, useEffect, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import {
  RiArrowLeftLine,
  RiShieldCheckLine,
  RiMailSendLine,
  RiLockPasswordLine,
  RiPauseCircleLine,
  RiPlayCircleLine,
} from 'react-icons/ri';
import { api } from '../api';
import { useNotify } from '../context/NotificationContext';
import { useConfirm } from '../context/ConfirmContext';

const TABS = [
  { id: 'overview', label: 'Overview' },
  { id: 'activity', label: 'Account Activity' },
  { id: 'subscription', label: 'Subscription' },
  { id: 'payments', label: 'Payment History' },
  { id: 'campaigns', label: 'Campaign Activity' },
  { id: 'accounts', label: 'Connected Email Accounts' },
  { id: 'notifications', label: 'Notifications' },
  { id: 'support', label: 'Support History' },
];

function fmt(iso) {
  if (!iso) return '—';
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? '—' : d.toLocaleString();
}

export default function AdminCustomerDetail() {
  const { id } = useParams();
  const notify = useNotify();
  const confirm = useConfirm();

  const [tab, setTab] = useState('overview');
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [busyAction, setBusyAction] = useState('');
  const [error, setError] = useState('');

  const loadDetail = useCallback(async () => {
    setLoading(true);
    try {
      const res = await api.get(`/admin/customers/${id}`);
      setData(res);
      setError('');
    } catch (e) {
      setError(e.message || 'Unable to load customer details');
    } finally {
      setLoading(false);
    }
  }, [id]);

  useEffect(() => {
    loadDetail();
  }, [loadDetail]);

  const runAction = async (actionName, endpoint, confirmTitle, confirmBody, payload = {}) => {
    const ok = await confirm({
      title: confirmTitle,
      message: confirmBody,
      confirmText: 'Confirm',
      cancelText: 'Cancel',
    });
    if (!ok) return;
    setBusyAction(actionName);
    try {
      const res = await api.post(`/admin/customers/${id}/${endpoint}`, payload);
      notify({ type: 'success', message: res.detail || `Action '${actionName}' completed.` });
      await loadDetail();
    } catch (e) {
      notify({ type: 'error', message: e.message || `Action failed` });
    } finally {
      setBusyAction('');
    }
  };

  if (loading && !data) {
    return <div className="p-8 text-sm text-slate-500">Loading customer profile…</div>;
  }

  if (error) {
    return (
      <div className="p-8 max-w-3xl mx-auto space-y-4">
        <Link to="/admin/customers" className="inline-flex items-center gap-1 text-xs font-semibold text-[#062056]">
          <RiArrowLeftLine /> Back to Customers
        </Link>
        <div className="rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-800">{error}</div>
      </div>
    );
  }

  const ov = data?.overview || {};
  const act = data?.account_activity || {};
  const sub = data?.subscription || {};
  const payments = data?.payment_history || [];
  const campaigns = data?.campaign_activity || [];
  const accounts = data?.connected_email_accounts || [];
  const notifications = data?.notifications || [];
  const support = data?.support_history || { admin_actions: [], lifecycle_emails: [] };

  return (
    <div className="min-h-0 flex-1 overflow-y-auto p-8 max-w-7xl mx-auto w-full space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div className="space-y-1">
          <Link to="/admin/customers" className="inline-flex items-center gap-1 text-xs font-semibold text-slate-500 hover:text-[#062056]">
            <RiArrowLeftLine /> Back to Customer Directory
          </Link>
          <div className="flex flex-wrap items-center gap-3">
            <h1 className="text-2xl font-bold text-[#062056]">{ov.full_name || ov.username}</h1>
            <span className="font-mono text-xs text-slate-500">#{ov.id}</span>
            <span
              className={`px-2.5 py-0.5 rounded-full text-xs font-semibold ${
                ov.is_active ? 'bg-emerald-100 text-emerald-700' : 'bg-red-100 text-red-700'
              }`}
            >
              {ov.is_active ? 'Active' : 'Suspended'}
            </span>
            {ov.is_super_admin && (
              <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-xs font-semibold bg-[#062056] text-[#84F500]">
                <RiShieldCheckLine /> Super Admin
              </span>
            )}
          </div>
          <p className="text-sm text-slate-600">{ov.email}</p>
        </div>

        {/* Administrative Actions */}
        <div className="flex flex-wrap items-center gap-2">
          {!ov.is_active ? (
            <button
              type="button"
              disabled={!!busyAction}
              onClick={() =>
                runAction(
                  'reactivate',
                  'reactivate',
                  'Reactivate Customer Account',
                  `Reactivate ${ov.email} so they can sign in and access their workspace?`
                )
              }
              className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl bg-emerald-600 text-white text-xs font-semibold hover:bg-emerald-700 disabled:opacity-50"
            >
              <RiPlayCircleLine /> Reactivate Account
            </button>
          ) : (
            !ov.is_super_admin && (
              <button
                type="button"
                disabled={!!busyAction}
                onClick={() =>
                  runAction(
                    'suspend',
                    'suspend',
                    'Suspend Customer Account',
                    `Suspend ${ov.email}? Their active sessions will be invalidated immediately until reactivated.`,
                    { reason: 'Suspended by administrator' }
                  )
                }
                className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl bg-red-600 text-white text-xs font-semibold hover:bg-red-700 disabled:opacity-50"
              >
                <RiPauseCircleLine /> Suspend Account
              </button>
            )
          )}

          <button
            type="button"
            disabled={!!busyAction}
            onClick={() =>
              runAction(
                'reset',
                'send-password-reset',
                'Send Password Reset Link',
                `Generate a new single-use reset link and email it to ${ov.email}?`
              )
            }
            className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl border border-slate-200 bg-white text-slate-700 text-xs font-semibold hover:bg-slate-50 disabled:opacity-50"
          >
            <RiLockPasswordLine /> Send Password Reset
          </button>

          <button
            type="button"
            disabled={!!busyAction}
            onClick={() =>
              runAction(
                'welcome',
                'resend-welcome',
                'Resend Welcome Email',
                `Send a branded welcome & onboarding email to ${ov.email}?`
              )
            }
            className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl bg-[#062056] text-white text-xs font-semibold hover:bg-[#0B2F70] disabled:opacity-50"
          >
            <RiMailSendLine /> Resend Welcome Email
          </button>
        </div>
      </div>

      {/* 8 Profile Tabs */}
      <div className="flex flex-wrap gap-1.5 border-b border-slate-200 pb-2">
        {TABS.map((t) => (
          <button
            key={t.id}
            type="button"
            onClick={() => setTab(t.id)}
            className={`px-3.5 py-2 rounded-xl text-xs font-semibold transition-colors ${
              tab === t.id
                ? 'bg-[#062056] text-[#84F500]'
                : 'bg-white text-slate-600 hover:bg-slate-100 border border-slate-200'
            }`}
          >
            {t.label}
          </button>
        ))}
      </div>

      {tab === 'overview' && (
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4">
          <div className="rounded-2xl border border-slate-200 bg-white p-5">
            <div className="text-xs text-slate-500">Current Plan</div>
            <div className="mt-1 text-lg font-bold text-[#062056]">{sub.plan_name}</div>
            <div className="text-xs text-slate-500 mt-1">Created via {ov.creation_method}</div>
          </div>
          <div className="rounded-2xl border border-slate-200 bg-white p-5">
            <div className="text-xs text-slate-500">Lifetime Paid</div>
            <div className="mt-1 text-lg font-bold text-[#062056]">{ov.total_payments_display}</div>
            <div className="text-xs text-slate-500 mt-1">{payments.length} transaction(s)</div>
          </div>
          <div className="rounded-2xl border border-slate-200 bg-white p-5">
            <div className="text-xs text-slate-500">Campaigns &amp; Inboxes</div>
            <div className="mt-1 text-lg font-bold text-[#062056]">{ov.total_campaigns} campaigns</div>
            <div className="text-xs text-slate-500 mt-1">{ov.connected_inboxes_count} connected inbox(es)</div>
          </div>
          <div className="rounded-2xl border border-slate-200 bg-white p-5">
            <div className="text-xs text-slate-500">Email Preferences</div>
            <div className="mt-1 text-sm font-bold text-[#062056]">
              Marketing: {ov.marketing_opt_in ? 'Opted In' : 'Not Opted In'}
            </div>
            <div className="text-xs text-slate-500 mt-1">
              Onboarding: {ov.lifecycle_opt_in ? 'Enabled' : 'Unsubscribed'}
            </div>
          </div>
        </div>
      )}

      {tab === 'activity' && (
        <div className="space-y-4">
          <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
            <div className="rounded-xl border border-slate-200 bg-white p-4">
              <div className="text-[11px] text-slate-500">Registered</div>
              <div className="text-xs font-semibold mt-1">{fmt(act.registration_at)}</div>
            </div>
            <div className="rounded-xl border border-slate-200 bg-white p-4">
              <div className="text-[11px] text-slate-500">Last Login</div>
              <div className="text-xs font-semibold mt-1">{fmt(act.last_login_at)}</div>
            </div>
            <div className="rounded-xl border border-slate-200 bg-white p-4">
              <div className="text-[11px] text-slate-500">Last Activity</div>
              <div className="text-xs font-semibold mt-1">{fmt(act.last_activity_at)}</div>
            </div>
            <div className="rounded-xl border border-slate-200 bg-white p-4">
              <div className="text-[11px] text-slate-500">Failed Login Attempts</div>
              <div className="text-sm font-bold text-red-600 mt-1">{act.failed_login_attempts ?? 0}</div>
            </div>
          </div>

          <div className="rounded-2xl border border-slate-200 bg-white overflow-hidden">
            <div className="px-5 py-3.5 border-b border-slate-200 font-semibold text-sm text-[#062056]">
              Login, Security &amp; Account Events
            </div>
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-50 text-slate-600">
                <tr>
                  <th className="px-4 py-2.5">Timestamp</th>
                  <th className="px-4 py-2.5">Event</th>
                  <th className="px-4 py-2.5">Method</th>
                  <th className="px-4 py-2.5">IP Address</th>
                  <th className="px-4 py-2.5">User Agent</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {(act.login_history || []).map((ev) => (
                  <tr key={ev.id}>
                    <td className="px-4 py-2.5 whitespace-nowrap text-slate-600">{fmt(ev.created_at)}</td>
                    <td className="px-4 py-2.5 font-semibold text-slate-800">{ev.event_type}</td>
                    <td className="px-4 py-2.5 text-slate-600">{ev.auth_method}</td>
                    <td className="px-4 py-2.5 font-mono text-slate-500">{ev.ip_address || '—'}</td>
                    <td className="px-4 py-2.5 text-slate-500 max-w-xs truncate">{ev.user_agent || '—'}</td>
                  </tr>
                ))}
                {(act.login_history || []).length === 0 && (
                  <tr><td colSpan={5} className="px-4 py-6 text-center text-slate-400">No recorded activity yet.</td></tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {tab === 'subscription' && (
        <div className="rounded-2xl border border-slate-200 bg-white p-6 space-y-4">
          <div className="grid grid-cols-1 md:grid-cols-3 gap-4 text-sm">
            <div><span className="text-slate-500 block text-xs">Plan Tier</span><strong>{sub.plan_name}</strong> ({sub.plan_tier})</div>
            <div><span className="text-slate-500 block text-xs">Started</span><strong>{fmt(sub.plan_started_at)}</strong></div>
            <div><span className="text-slate-500 block text-xs">Expires</span><strong>{sub.plan_expires_at ? fmt(sub.plan_expires_at) : 'Never'}</strong></div>
            <div><span className="text-slate-500 block text-xs">Inbox Quota</span><strong>{sub.used_inboxes} / {sub.max_inboxes}</strong></div>
            <div><span className="text-slate-500 block text-xs">Email Sends Quota</span><strong>{(sub.used_sends ?? 0).toLocaleString()} / {(sub.max_emails_limit ?? 0).toLocaleString()}</strong></div>
            <div><span className="text-slate-500 block text-xs">Active Contacts</span><strong>{(sub.used_contacts ?? 0).toLocaleString()} / {(sub.max_contacts_limit ?? 0).toLocaleString()}</strong></div>
            <div><span className="text-slate-500 block text-xs">Days Remaining</span><strong>{sub.days_remaining ?? '—'}</strong></div>
            <div><span className="text-slate-500 block text-xs">Status</span><strong>{sub.is_expired ? 'Expired' : 'Active'}</strong></div>
          </div>
          <div>
            <h3 className="text-xs font-bold uppercase text-slate-500 mb-2">Billing Reminders Sent</h3>
            {(sub.reminders_sent || []).length === 0 ? (
              <p className="text-xs text-slate-400">No expiration reminders sent yet.</p>
            ) : (
              <ul className="text-xs space-y-1">
                {sub.reminders_sent.map((r, i) => (
                  <li key={i}>{r.reminder_type} — {fmt(r.sent_at)}</li>
                ))}
              </ul>
            )}
          </div>
        </div>
      )}

      {tab === 'payments' && (
        <div className="rounded-2xl border border-slate-200 bg-white overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="bg-slate-50 text-slate-600">
              <tr>
                <th className="px-4 py-3">Date</th>
                <th className="px-4 py-3">Plan</th>
                <th className="px-4 py-3">Amount</th>
                <th className="px-4 py-3">Status</th>
                <th className="px-4 py-3">Receipt #</th>
                <th className="px-4 py-3">Verification</th>
                <th className="px-4 py-3">Razorpay Payment ID</th>
                <th className="px-4 py-3 text-right">Receipts</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {payments.map((p) => (
                <tr key={p.id}>
                  <td className="px-4 py-3 text-slate-600">{fmt(p.receipt_created_at || p.created_at)}</td>
                  <td className="px-4 py-3 font-semibold">{p.plan_name}</td>
                  <td className="px-4 py-3 font-bold text-[#062056]">{p.amount_display}</td>
                  <td className="px-4 py-3 capitalize">{p.status}</td>
                  <td className="px-4 py-3 font-mono">{p.receipt_number || '—'}</td>
                  <td className="px-4 py-3 font-bold text-[11px]">{p.verification_status || '—'}</td>
                  <td className="px-4 py-3 font-mono text-slate-500">{p.razorpay_payment_id || p.razorpay_order_id}</td>
                  <td className="px-4 py-3 text-right space-x-2 whitespace-nowrap">
                    {(p.verify_url || p.verification_token) && (
                      <Link
                        to={p.verify_url || `/verify/receipt/${p.verification_token}`}
                        className="inline-flex items-center gap-1 rounded-md border border-slate-200 px-2 py-1 text-[11px] font-semibold text-[#062056] hover:bg-slate-100 no-underline"
                      >
                        View
                      </Link>
                    )}
                    {p.pdf_url && (
                      <a
                        href={p.pdf_url}
                        className="inline-flex items-center gap-1 rounded-md bg-[#062056] px-2 py-1 text-[11px] font-semibold text-white hover:bg-[#0B2F70] no-underline"
                      >
                        PDF
                      </a>
                    )}
                  </td>
                </tr>
              ))}
              {payments.length === 0 && (
                <tr><td colSpan={8} className="px-4 py-6 text-center text-slate-400">No payments recorded.</td></tr>
              )}
            </tbody>
          </table>
        </div>
      )}

      {tab === 'campaigns' && (
        <div className="rounded-2xl border border-slate-200 bg-white overflow-hidden">
          <table className="w-full text-left text-xs">
            <thead className="bg-slate-50 text-slate-600">
              <tr>
                <th className="px-4 py-3">Campaign</th>
                <th className="px-4 py-3">Status</th>
                <th className="px-4 py-3">Leads</th>
                <th className="px-4 py-3">Sent</th>
                <th className="px-4 py-3">Replies</th>
                <th className="px-4 py-3">Created</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {campaigns.map((c) => (
                <tr key={c.id}>
                  <td className="px-4 py-3 font-semibold text-[#062056]">{c.name}</td>
                  <td className="px-4 py-3 capitalize">{c.status}</td>
                  <td className="px-4 py-3">{c.leads_count}</td>
                  <td className="px-4 py-3">{c.sent_count}</td>
                  <td className="px-4 py-3">{c.replies_count}</td>
                  <td className="px-4 py-3 text-slate-500">{fmt(c.created_at)}</td>
                </tr>
              ))}
              {campaigns.length === 0 && (
                <tr><td colSpan={6} className="px-4 py-6 text-center text-slate-400">No campaigns created.</td></tr>
              )}
            </tbody>
          </table>
        </div>
      )}

      {tab === 'accounts' && (
        <div className="rounded-2xl border border-slate-200 bg-white overflow-hidden">
          <table className="w-full text-left text-xs">
            <thead className="bg-slate-50 text-slate-600">
              <tr>
                <th className="px-4 py-3">Email</th>
                <th className="px-4 py-3">Provider</th>
                <th className="px-4 py-3">Connection State</th>
                <th className="px-4 py-3">Daily Limit</th>
                <th className="px-4 py-3">Last Refresh / Error</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {accounts.map((acc) => (
                <tr key={acc.inbox_id}>
                  <td className="px-4 py-3 font-semibold text-[#062056]">
                    <div>{acc.email}</div>
                    {acc.display_name && <div className="text-[11px] font-normal text-slate-500">{acc.display_name}</div>}
                  </td>
                  <td className="px-4 py-3 uppercase">{acc.provider}</td>
                  <td className="px-4 py-3">
                    <span
                      className={`px-2 py-0.5 rounded-full text-[11px] font-semibold ${
                        acc.severity === 'error'
                          ? 'bg-red-100 text-red-700'
                          : acc.severity === 'warning'
                            ? 'bg-amber-100 text-amber-800'
                            : 'bg-emerald-100 text-emerald-700'
                      }`}
                    >
                      {acc.connection_label}
                    </span>
                  </td>
                  <td className="px-4 py-3">{acc.max_emails_per_day}/day</td>
                  <td className="px-4 py-3 text-slate-600 max-w-sm">
                    {acc.reason || acc.last_error || (acc.last_refresh_at ? `Refreshed ${fmt(acc.last_refresh_at)}` : 'Healthy')}
                  </td>
                </tr>
              ))}
              {accounts.length === 0 && (
                <tr><td colSpan={5} className="px-4 py-6 text-center text-slate-400">No connected email accounts.</td></tr>
              )}
            </tbody>
          </table>
        </div>
      )}

      {tab === 'notifications' && (
        <div className="rounded-2xl border border-slate-200 bg-white overflow-hidden">
          <table className="w-full text-left text-xs">
            <thead className="bg-slate-50 text-slate-600">
              <tr>
                <th className="px-4 py-3">Timestamp</th>
                <th className="px-4 py-3">Type</th>
                <th className="px-4 py-3">Title</th>
                <th className="px-4 py-3">Read</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {notifications.map((n) => (
                <tr key={n.id}>
                  <td className="px-4 py-3 text-slate-500">{fmt(n.created_at)}</td>
                  <td className="px-4 py-3 font-mono">{n.event_type}</td>
                  <td className="px-4 py-3 text-slate-800">{n.title}</td>
                  <td className="px-4 py-3">{n.read ? 'Read' : 'Unread'}</td>
                </tr>
              ))}
              {notifications.length === 0 && (
                <tr><td colSpan={4} className="px-4 py-6 text-center text-slate-400">No notifications recorded.</td></tr>
              )}
            </tbody>
          </table>
        </div>
      )}

      {tab === 'support' && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
          <div className="rounded-2xl border border-slate-200 bg-white overflow-hidden">
            <div className="px-5 py-3.5 border-b border-slate-200 font-semibold text-sm text-[#062056]">
              Admin Audit Trail
            </div>
            <div className="divide-y divide-slate-100 text-xs">
              {(support.admin_actions || []).map((a) => (
                <div key={a.id} className="px-5 py-3">
                  <div className="flex items-center justify-between">
                    <span className="font-bold text-slate-800">{a.action}</span>
                    <span className="text-slate-400">{fmt(a.created_at)}</span>
                  </div>
                  <div className="text-slate-500 mt-0.5">
                    Admin #{a.admin_user_id} · IP {a.ip_address || '—'}
                  </div>
                </div>
              ))}
              {(support.admin_actions || []).length === 0 && (
                <div className="p-6 text-center text-slate-400">No admin actions logged.</div>
              )}
            </div>
          </div>

          <div className="rounded-2xl border border-slate-200 bg-white overflow-hidden">
            <div className="px-5 py-3.5 border-b border-slate-200 font-semibold text-sm text-[#062056]">
              Automated Lifecycle Emails
            </div>
            <div className="divide-y divide-slate-100 text-xs">
              {(support.lifecycle_emails || []).map((m) => (
                <div key={m.id} className="px-5 py-3">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-semibold text-slate-800 truncate">{m.subject}</span>
                    <span className="px-2 py-0.5 rounded-full bg-slate-100 text-slate-700 text-[10px] font-bold uppercase">{m.status}</span>
                  </div>
                  <div className="text-slate-500 mt-0.5">
                    {m.event_key} ({m.provider}) · {fmt(m.sent_at || m.created_at)}
                  </div>
                </div>
              ))}
              {(support.lifecycle_emails || []).length === 0 && (
                <div className="p-6 text-center text-slate-400">No lifecycle emails sent yet.</div>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
