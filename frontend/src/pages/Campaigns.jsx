import { useState, useEffect, useCallback, useRef } from 'react';
import { Link } from 'react-router-dom';
import { RiAddLine, RiBarChartBoxLine } from 'react-icons/ri';
import { api, apiCache } from '../api';
import { Button } from '../components/ui/Button';
import { Card } from '../components/ui/Card';
import { useConfirm } from '../context/ConfirmContext';
import { useNotify } from '../context/NotificationContext';

const PAGE_SIZE = 50;
const DEFAULT_CAMPAIGNS_KEY = '/campaigns?page=1&page_size=50&sort=priority';

export default function Campaigns() {
  const initialCached = apiCache.get(DEFAULT_CAMPAIGNS_KEY);
  const [items, setItems] = useState(() => initialCached?.items || []);
  const [total, setTotal] = useState(() => initialCached?.total || 0);
  const [page, setPage] = useState(1);
  const [search, setSearch] = useState('');
  const [query, setQuery] = useState('');
  const [sort, setSort] = useState('priority');
  const [loading, setLoading] = useState(!initialCached);
  const [error, setError] = useState(null);

  // scheduling strategy from server ("priority" or other)
  const [strategy, setStrategy] = useState(
    () => apiCache.get('/settings/scheduling-strategy')?.scheduling_strategy || 'priority'
  );
  const [orderChanged, setOrderChanged] = useState(false);
  const dragSrcIdx = useRef(null);
  const confirm = useConfirm();
  const notify = useNotify();

  useEffect(() => {
    const timer = setTimeout(() => { setQuery(search.trim()); setPage(1); }, 250);
    return () => clearTimeout(timer);
  }, [search]);

  useEffect(() => {
    const controller = new AbortController();
    api.get('/settings/scheduling-strategy', { signal: controller.signal })
      .then(d => setStrategy(d.scheduling_strategy || 'priority'))
      .catch(() => {});
    return () => controller.abort();
  }, []);

  const load = useCallback(async (signal) => {
    if (signal?.aborted) return;
    const params = new URLSearchParams({ page: String(page), page_size: String(PAGE_SIZE), sort });
    if (query) params.set('search', query);
    const url = `/campaigns?${params}`;
    const cached = apiCache.get(url);
    if (cached) {
      setItems(cached.items || []);
      setTotal(cached.total || 0);
      setLoading(false);
    } else {
      setLoading(true);
    }
    try {
      const data = await api.get(url, { signal });
      if (signal?.aborted) return;
      setItems(data.items || []);
      setTotal(data.total || 0);
      setOrderChanged(false);
      setError(null);
    } catch (e) {
      if (e.name === 'AbortError' || signal?.aborted) return;
      if (!cached) setError('Failed to load campaigns');
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, [page, query, sort]);

  useEffect(() => {
    const controller = new AbortController();
    load(controller.signal);
    return () => controller.abort();
  }, [load]);

  const isPriority = strategy === 'priority';
  const MAX_REORDER_CAMPAIGNS = 1000;
  const canReorder = isPriority && sort === 'priority' && !query && total <= MAX_REORDER_CAMPAIGNS;
  const lastPage = Math.max(1, Math.ceil(total / PAGE_SIZE));

  // drag and drop helpers (only used when strategy === 'priority')
  const onDragStart = (e, idx) => {
    dragSrcIdx.current = idx;
    e.currentTarget.classList.add('dragging');
    e.dataTransfer.effectAllowed = 'move';
  };
  const onDragOver = (e) => {
    e.preventDefault();
    e.dataTransfer.dropEffect = 'move';
    e.currentTarget.classList.add('drag-over');
  };
  const onDragLeave = (e) => {
    e.currentTarget.classList.remove('drag-over');
  };
  const onDrop = (e, idx) => {
    e.preventDefault();
    e.currentTarget.classList.remove('drag-over');
    const src = dragSrcIdx.current;
    if (src === null || src === idx) return;
    const newList = [...items];
    const [moved] = newList.splice(src, 1);
    newList.splice(idx, 0, moved);
    setItems(newList);
    setOrderChanged(true);
  };
  const onDragEnd = (e) => {
    e.currentTarget.classList.remove('dragging');
    dragSrcIdx.current = null;
  };

  const saveOrder = async () => {
    if (!orderChanged) return;
    try {
      let campaignIds = items.map(c => c.id);
      if (total > PAGE_SIZE) {
        // The backend renumbers every id it receives, so a single page cannot
        // be posted alone. Splice this page's new order into the full
        // priority-ordered id list and post that.
        const options = await api.get(`/campaigns/options?limit=${MAX_REORDER_CAMPAIGNS}`);
        const allIds = options.map(c => c.id);
        allIds.splice((page - 1) * PAGE_SIZE, campaignIds.length, ...campaignIds);
        campaignIds = allIds;
      }
      await api.post('/campaigns/reorder', { campaign_ids: campaignIds });
      setOrderChanged(false);
      notify({ type: 'success', message: 'Order saved' });
      load();
    } catch (e) {
      notify({ type: 'error', message: 'Error saving order' });
    }
  };

  const togglePause = async (id, paused, name, approvalStatus) => {
    const isCancelled = (approvalStatus || '').toUpperCase() === 'CANCELLED';
    const isDraftOrPending = ['DRAFT', 'PENDING_APPROVAL'].includes((approvalStatus || '').toUpperCase());
    if (paused && (isDraftOrPending || isCancelled)) {
      notify({ type: 'info', message: 'Open the campaign to review settings and click Start Campaign to approve sending.' });
      return;
    }
    const ok = await confirm(`${paused ? 'Resume' : 'Pause'} campaign "${name}"?`);
    if (!ok) return;
    if (paused) {
      await api.post(`/campaigns/${id}/resume`);
    } else {
      await api.post(`/campaigns/${id}/pause`);
    }
    load();
  };
  const deleteCampaign = async (id, name) => {
    const ok = await confirm(`Delete campaign "${name}"? This cannot be undone.`);
    if (!ok) return;
    await api.del(`/campaigns/${id}`);
    load();
  };
  const duplicateCampaign = async (id, name) => {
    const ok = await confirm(`Duplicate campaign "${name}"?`);
    if (!ok) return;
    const c = await api.post(`/campaigns/${id}/duplicate`);
    notify({ type: 'success', message: 'Campaign duplicated: ' + c.name });
    load();
  };

  if (error) {
    return <div className="p-8 text-red-600">{error}</div>;
  }

  const banner = isPriority ? (
    <div className="glass-card inline-flex flex-wrap items-center gap-2 rounded-xl px-3.5 py-2 text-xs text-slate-600 animate-fade-up">
      <span className="font-semibold text-[#062056]">Priority Strategy</span>
      <span className="text-slate-300">·</span>
      <span>{canReorder ? 'Drag rows to reorder send priority' : `Reorder needs priority sort, no search, and ≤${MAX_REORDER_CAMPAIGNS} campaigns`}</span>
      <span className="text-slate-300">·</span>
      <Link to="/settings#general" className="font-semibold text-[#0B2F70] hover:underline">Change strategy</Link>
    </div>
  ) : null;

  return (
    <div className="min-h-0 flex-1 overflow-y-auto px-4 sm:px-6 lg:px-8 pt-6 pb-20 space-y-5">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between animate-fade-up">
        <div>
          <h1 className="text-2xl font-extrabold tracking-tight text-[#062056]">Campaigns</h1>
          <p className="text-sm text-slate-500 mt-0.5">
            Build outreach sequences, manage priority order, and monitor delivery progress.
          </p>
        </div>
        <div className="flex items-center gap-2.5">
          <Button as={Link} to="/analytics" variant="outline" size="sm" className="no-underline hover:no-underline gap-1.5">
            <RiBarChartBoxLine className="text-sm" />
            <span>Analytics</span>
          </Button>
          <Button as={Link} to="/campaigns/add" variant="lime" size="sm" className="no-underline hover:no-underline gap-1.5">
            <RiAddLine className="text-sm" />
            <span>Create campaign</span>
          </Button>
        </div>
      </div>

      {banner}

      <div className="rounded-2xl border border-slate-200/85 bg-white/90 px-4 py-3 shadow-sm animate-fade-up stagger-1">
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2.5">
            <label htmlFor="campaigns-search" className="sr-only">Search campaigns</label>
            <input
              id="campaigns-search"
              name="campaignSearch"
              value={search}
              onChange={e => setSearch(e.target.value)}
              placeholder="Search campaigns…"
              className="rounded-xl border border-slate-200 bg-slate-50/70 px-3 py-1.5 text-sm w-full sm:w-64 focus:bg-white focus:border-[#0B2F70] focus:outline-none focus:ring-2 focus:ring-[#0B2F70]/15"
            />
            <label htmlFor="campaigns-sort" className="sr-only">Sort campaigns</label>
            <select
              id="campaigns-sort"
              name="campaignSort"
              value={sort}
              onChange={e => { setSort(e.target.value); setPage(1); }}
              className="rounded-xl border border-slate-200 bg-white px-3 py-1.5 text-sm w-full sm:w-44 focus:border-[#0B2F70] focus:outline-none focus:ring-2 focus:ring-[#0B2F70]/15"
            >
              <option value="priority">Sort: Priority</option>
              <option value="name">Sort: Name</option>
              <option value="created">Sort: Newest</option>
            </select>
          </div>
          <span className="inline-flex items-center self-start sm:self-auto rounded-full bg-slate-100 px-3 py-1 text-xs font-semibold text-slate-600 whitespace-nowrap">
            {total === 0 ? '0 campaigns' : `${(page - 1) * PAGE_SIZE + 1}–${Math.min(page * PAGE_SIZE, total)} of ${total}`}
          </span>
        </div>
      </div>

      {!loading && items.length === 0 && (
        <Card variant="subtle" className="text-center py-10 space-y-2 animate-fade-up">
          <p className="text-sm font-semibold text-[#062056]">
            {query ? 'No campaigns match this search.' : 'No campaigns yet'}
          </p>
          {!query && (
            <div className="pt-1">
              <Button as={Link} to="/campaigns/add" variant="default" size="sm">Create your first campaign</Button>
            </div>
          )}
        </Card>
      )}

      {items.length > 0 && (
        <>
          <Card variant="elevated" className="overflow-x-auto p-0 animate-fade-up stagger-2">
            <table className="w-full table-auto border-collapse min-w-[720px]">
            <thead>
              <tr className="bg-slate-50/90 text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                {isPriority && <><th className="py-3.5 pl-4 w-8"></th><th className="py-3.5 px-2 w-10 text-left">#</th></>}
                <th className="py-3.5 px-4 text-left">Campaign</th>
                <th className="py-3.5 px-3 text-left">Status</th>
                <th className="py-3.5 px-3 text-center">Progress</th>
                <th className="py-3.5 px-3 text-center">Replies</th>
                <th className="py-3.5 px-4 text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="text-sm">
              {items.map((c, idx) => {
                // compute simple progress metrics using the stats object supplied by
                // the backend.  we assume stats always exists because the schema
                // defaults to zero-values.
                const stats = c.stats || {};
                const totalLeads = stats.total_leads || 0;
                const emailsSent = stats.emails_sent || 0;
                const scheduled = stats.scheduled || 0; // newly added field
                // instead of assuming every enrolled lead will receive every
                // sequence, compute progress as sent / (sent + scheduled).  slots
                // are removed when a lead replies, so replied leads immediately
                // appear "complete".
                const denom = emailsSent + scheduled;
                const percent = denom > 0 ? Math.round((emailsSent / denom) * 100) : 0;
                const replies = stats.replies || 0;
                const replyRate = emailsSent > 0 ? Math.round((replies / emailsSent) * 100) : 0;

                // Determine campaign state for display
                // When paused: scheduled slots were cleared, so denom == emailsSent
                // which makes percent = 100%, but it's misleading.
                const isCompleted = !c.paused && scheduled === 0 && emailsSent > 0;
                const isPaused = !!c.paused;

                // For paused campaigns, compute progress against total leads
                // to give a better sense of how far we got
                const pausedPercent = isPaused && totalLeads > 0
                  ? Math.round((emailsSent / totalLeads) * 100)
                  : 0;

                // Build a short reason line for paused / completed
                const reasonParts = [];
                if (replies > 0) reasonParts.push(`${replies} replied`);
                const bounced = stats.bounced || 0;
                if (bounced > 0) reasonParts.push(`${bounced} bounced`);
                const unsubscribed = stats.unsubscribed || 0;
                if (unsubscribed > 0) reasonParts.push(`${unsubscribed} unsub`);
                const needsCustom = stats.needs_custom_email || 0;
                if (needsCustom > 0) reasonParts.push(`${needsCustom} needs custom`);

                // Status display
                const approval = (c.approval_status || (c.paused ? 'PAUSED' : 'APPROVED')).toUpperCase();
                let statusLabel, statusClass;
                if (approval === 'CANCELLED' || c.status === 'cancelled') {
                  statusLabel = 'Cancelled';
                  statusClass = 'inline-flex items-center rounded-full bg-rose-100 text-rose-700 px-2.5 py-0.5 text-xs font-semibold';
                } else if (approval === 'DRAFT' || c.status === 'draft') {
                  statusLabel = 'Draft · Not Sending';
                  statusClass = 'inline-flex items-center rounded-full bg-slate-100 text-slate-600 px-2.5 py-0.5 text-xs font-semibold';
                } else if (approval === 'PENDING_APPROVAL' || c.status === 'pending_approval') {
                  statusLabel = 'Pending Approval';
                  statusClass = 'inline-flex items-center rounded-full bg-amber-100 text-amber-800 px-2.5 py-0.5 text-xs font-semibold';
                } else if (isPaused) {
                  statusLabel = 'Paused';
                  statusClass = 'inline-flex items-center rounded-full bg-amber-100 text-amber-800 px-2.5 py-0.5 text-xs font-semibold';
                } else if (isCompleted) {
                  statusLabel = 'Completed';
                  statusClass = 'inline-flex items-center rounded-full bg-emerald-100 text-emerald-800 px-2.5 py-0.5 text-xs font-semibold';
                } else if (needsCustom > 0 && totalLeads === needsCustom) {
                  statusLabel = 'Needs Writing';
                  statusClass = 'inline-flex items-center rounded-full bg-purple-100 text-purple-800 px-2.5 py-0.5 text-xs font-semibold';
                } else if (totalLeads === 0) {
                  statusLabel = 'Ready · 0 Leads';
                  statusClass = 'inline-flex items-center rounded-full bg-slate-100 text-slate-600 px-2.5 py-0.5 text-xs font-semibold';
                } else {
                  statusLabel = 'Active';
                  statusClass = 'inline-flex items-center rounded-full bg-lime-100 text-[#062056] px-2.5 py-0.5 text-xs font-semibold';
                }

                // Progress bar colour
                const barColor = isPaused ? 'bg-amber-400' : isCompleted ? 'bg-emerald-500' : 'bg-[#0B2F70]';

                return (
                  <tr
                    key={c.id}
                    draggable={canReorder}
                    onDragStart={e => canReorder && onDragStart(e, idx)}
                    onDragOver={e => canReorder && onDragOver(e)}
                    onDragLeave={e => canReorder && onDragLeave(e)}
                    onDrop={e => canReorder && onDrop(e, idx)}
                    onDragEnd={e => canReorder && onDragEnd(e)}
                    className="hover:bg-slate-50/80 transition-colors"
                  >
                    {isPriority && (
                      <>
                        <td className="py-3 pl-4">
                          <span className={`text-slate-400 ${canReorder ? 'cursor-grab hover:text-[#062056]' : 'opacity-30'}`}>&#8942;&#8942;</span>
                        </td>
                        <td className="py-3 px-2 text-slate-500 text-xs font-mono">{c.priority}</td>
                      </>
                    )}
                    <td className="py-3.5 px-4 font-semibold">
                      <Link
                        to={`/campaigns/${c.id}`}
                        className={isPaused ? 'text-slate-600 hover:text-[#062056]' : 'text-[#062056] hover:text-[#0B2F70]'}
                      >
                        {c.name}
                      </Link>
                    </td>
                    <td className="py-3 px-3">
                      <span className={statusClass}>{statusLabel}</span>
                    </td>
                    <td className="py-3 px-3 text-center">
                      <div className="w-32 inline-block bg-slate-200/80 rounded-full h-2 overflow-hidden">
                        <div
                          className={`${barColor} h-2 rounded-full transition-all duration-300`}
                          style={{ width: `${isPaused ? pausedPercent : percent}%` }}
                        />
                      </div>
                      <div className="text-xs font-medium text-slate-600 mt-1">
                        {isPaused ? (
                          <span className="text-amber-700">{emailsSent} sent of {totalLeads} lead{totalLeads !== 1 ? 's' : ''}</span>
                        ) : isCompleted ? (
                          <span className="text-emerald-700">{emailsSent} sent — complete</span>
                        ) : (
                          <span>{emailsSent} / {denom} ({percent}%)</span>
                        )}
                      </div>
                      {reasonParts.length > 0 && (
                        <div className="text-[10px] text-slate-400 mt-0.5">{reasonParts.join(' · ')}</div>
                      )}
                    </td>
                    <td className="py-3 px-3 text-center font-mono text-slate-700">
                      {replies} ({replyRate}%)
                    </td>
                    <td className="py-3 px-4">
                      <div className="flex flex-wrap justify-end gap-2">
                        <Button as={Link} to={`/campaigns/${c.id}`} variant="outline" size="sm">View</Button>
                        {['DRAFT', 'PENDING_APPROVAL', 'CANCELLED'].includes(approval) ? (
                          <Button as={Link} to={`/campaigns/${c.id}`} variant="outline" size="sm">Review & Start</Button>
                        ) : (
                          <Button variant="outline" size="sm" onClick={() => togglePause(c.id, c.paused, c.name, approval)}>
                            {c.paused ? 'Resume' : 'Pause'}
                          </Button>
                        )}
                        <Button variant="outline" size="sm" onClick={() => duplicateCampaign(c.id, c.name)}>Duplicate</Button>
                        <Button variant="danger" size="sm" onClick={() => deleteCampaign(c.id, c.name)}>Delete</Button>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          </Card>

          {isPriority && orderChanged && (
            <div className="mt-4 flex items-center gap-4">
              <Button
                variant="default"
                size="md"
                onClick={saveOrder}
              >
                Save priority order
              </Button>
              <span className="text-green-600 text-sm">Unsaved changes</span>
            </div>
          )}
        </>
      )}

      {lastPage > 1 && (
        <div className="flex items-center gap-3">
          <Button variant="outline" size="sm" disabled={page <= 1} onClick={() => setPage(p => Math.max(1, p - 1))}>
            Previous
          </Button>
          <span className="text-sm text-slate-600">Page {page} of {lastPage}</span>
          <Button variant="outline" size="sm" disabled={page >= lastPage} onClick={() => setPage(p => p + 1)}>
            Next
          </Button>
        </div>
      )}
    </div>
  );
}
