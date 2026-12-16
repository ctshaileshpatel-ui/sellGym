import { useEffect, useState } from 'react';
import { useParams, Link } from 'react-router-dom';
import { RiShieldCheckLine, RiErrorWarningLine, RiFilePdfLine } from 'react-icons/ri';
import BrandLogo from '../components/BrandLogo';

function formatDate(iso) {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '—';
  return d.toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' });
}

export default function VerifyReceipt() {
  const { token } = useParams();
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let cancelled = false;
    fetch(`/api/billing/verify-receipt/${encodeURIComponent(token || '')}`)
      .then((r) => (r.ok ? r.json() : { valid: false }))
      .then((json) => {
        if (!cancelled) setData(json);
      })
      .catch(() => {
        if (!cancelled) setData({ valid: false });
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [token]);

  return (
    <div className="min-h-screen bg-gradient-to-br from-slate-50 via-white to-lime-50/40 flex flex-col items-center justify-center px-4 py-12">
      <div className="max-w-lg w-full bg-white rounded-2xl border border-slate-200 shadow-xl p-8 space-y-6">
        <div className="flex justify-center">
          <BrandLogo variant="full" />
        </div>

        {loading ? (
          <div className="py-10 text-center text-sm text-slate-500">
            Verifying cryptographic receipt token…
          </div>
        ) : data?.valid ? (
          <div className="space-y-6">
            <div className="rounded-xl bg-emerald-50 border border-emerald-200 p-4 flex items-center gap-3">
              <div className="h-10 w-10 rounded-full bg-emerald-600 text-white flex items-center justify-center shrink-0">
                <RiShieldCheckLine className="text-2xl" />
              </div>
              <div>
                <h1 className="text-base font-bold text-emerald-950">
                  Verified Authentic sellGym Receipt
                </h1>
                <p className="text-xs text-emerald-800">
                  Confirmed directly against sellGym production payment records.
                </p>
              </div>
            </div>

            <div className="grid grid-cols-2 gap-4 text-xs bg-slate-50 rounded-xl p-5 border border-slate-200">
              <div>
                <div className="text-slate-500">Receipt Number</div>
                <div className="font-mono font-bold text-[#062056] text-sm mt-0.5">{data.receipt_number}</div>
              </div>
              <div>
                <div className="text-slate-500">Payment Status</div>
                <div className="mt-0.5">
                  <span className="inline-block px-2 py-0.5 rounded-full bg-emerald-100 text-emerald-800 font-bold text-[11px]">
                    {data.status}
                  </span>
                </div>
              </div>
              <div>
                <div className="text-slate-500">Account Email</div>
                <div className="font-semibold text-slate-900 mt-0.5">{data.masked_email}</div>
              </div>
              <div>
                <div className="text-slate-500">Amount Paid</div>
                <div className="font-bold text-[#062056] text-sm mt-0.5">{data.amount_display}</div>
              </div>
              <div>
                <div className="text-slate-500">Plan Purchased</div>
                <div className="font-semibold text-slate-900 mt-0.5">{data.plan_name}</div>
              </div>
              <div>
                <div className="text-slate-500">Date Issued</div>
                <div className="font-semibold text-slate-900 mt-0.5">{formatDate(data.issued_at)}</div>
              </div>
              <div className="col-span-2">
                <div className="text-slate-500">Billing Coverage</div>
                <div className="font-semibold text-slate-900 mt-0.5">
                  {formatDate(data.billing_period_start)} – {formatDate(data.billing_period_end)}
                </div>
              </div>
              {data.transaction_ref && (
                <div className="col-span-2">
                  <div className="text-slate-500">Transaction Reference</div>
                  <div className="font-mono text-slate-700 mt-0.5 break-all">{data.transaction_ref}</div>
                </div>
              )}
            </div>

            {data.qr_data_uri && (
              <div className="flex items-center justify-between gap-4 border border-slate-200 rounded-xl p-4">
                <div className="text-xs text-slate-600">
                  Scan this QR code anytime to verify receipt authenticity at{' '}
                  <span className="font-semibold text-[#062056]">app.sellgym.in</span>.
                </div>
                <img
                  src={data.qr_data_uri}
                  alt={`QR Verification ${data.receipt_number}`}
                  className="w-20 h-20 rounded-lg border border-slate-200 shrink-0"
                />
              </div>
            )}

            <div className="flex flex-wrap items-center justify-between gap-3 pt-2">
              {data.pdf_url && (
                <a
                  href={data.pdf_url}
                  className="inline-flex items-center gap-1.5 rounded-xl bg-[#062056] px-4 py-2.5 text-xs font-bold text-white hover:bg-[#0B2F70] no-underline hover:no-underline"
                >
                  <RiFilePdfLine className="text-base" />
                  <span>Download Official PDF</span>
                </a>
              )}
              <Link
                to="/billing"
                className="text-xs font-semibold text-slate-600 hover:text-[#062056] no-underline hover:underline"
              >
                Open sellGym Billing →
              </Link>
            </div>
          </div>
        ) : (
          <div className="space-y-4">
            <div className="rounded-xl bg-red-50 border border-red-200 p-5 flex items-start gap-3">
              <RiErrorWarningLine className="text-2xl text-red-600 shrink-0 mt-0.5" />
              <div>
                <h1 className="text-base font-bold text-red-900">
                  Invalid or Unverified Receipt
                </h1>
                <p className="text-xs text-red-800 mt-1 leading-relaxed">
                  No verified payment receipt matches this verification token. The link may have been mistyped or tampered with.
                </p>
              </div>
            </div>
            <div className="text-center text-xs text-slate-500">
              Need assistance? Email{' '}
              <a href="mailto:shaileshvpatel18@gmail.com" className="font-semibold text-[#062056]">
                shaileshvpatel18@gmail.com
              </a>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
