import { useState, useEffect, useRef, useMemo } from 'react';
import { Link } from 'react-router-dom';
import {
  RiSendPlaneLine,
  RiMailOpenLine,
  RiChat3Line,
  RiCursorLine,
  RiPulseLine,
  RiAddLine,
  RiInboxLine,
  RiMailLine,
  RiArrowRightUpLine,
} from 'react-icons/ri';
import { api, apiCache } from '../api';
import { useAuth } from '../context/AuthContext';
import { Button } from '../components/ui/Button';
import { Card } from '../components/ui/Card';
import DatePicker from '../components/ui/DatePicker';
import {
  ResponsiveContainer,
  AreaChart as ReAreaChart,
  Area,
  XAxis,
  YAxis,
  Tooltip,
  CartesianGrid,
} from 'recharts';

const BOARD_PAGE_SIZE = 50;

function plural(n, singular, pluralWord) {
  return `${n.toLocaleString()} ${n === 1 ? singular : (pluralWord || `${singular}s`)}`;
}

// Fill every day in [start, end] with zeros where no data exists
function fillDateRange(dataMap, startDate, endDate) {
  const result = [];
  if (!startDate || !endDate) return Object.values(dataMap).sort((a, b) => a.date.localeCompare(b.date));
  const cur = new Date(startDate + 'T00:00:00');
  const end = new Date(endDate + 'T00:00:00');
  while (cur <= end) {
    const iso = localIso(cur);
    result.push(dataMap[iso] || { date: iso, sent: 0, totalOpens: 0, uniqueOpens: 0, totalReplies: 0, totalClicks: 0, uniqueClicks: 0 });
    cur.setDate(cur.getDate() + 1);
  }
  return result;
}

function localIso(dt) {
  return `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, '0')}-${String(dt.getDate()).padStart(2, '0')}`;
}

function buildPresets(serverToday) {
  const t = serverToday || new Date();
  const todayStr = localIso(t);
  const d = (offset) => {
    const dt = new Date(t);
    dt.setDate(dt.getDate() + offset);
    return localIso(dt);
  };
  const monday = (dt) => {
    const x = new Date(dt);
    const day = x.getDay();
    x.setDate(x.getDate() - (day === 0 ? 6 : day - 1));
    return x;
  };
  const lastWeekEnd = new Date(monday(t));
  lastWeekEnd.setDate(lastWeekEnd.getDate() - 1);
  const lastWeekStart = localIso(monday(lastWeekEnd));
  const lastMonthStart = localIso(new Date(t.getFullYear(), t.getMonth() - 1, 1));
  const lastMonthEnd = localIso(new Date(t.getFullYear(), t.getMonth(), 0));
  return [
    { label: 'Last 7 Days', start: d(-6), end: todayStr },
    { label: 'Last Week', start: lastWeekStart, end: localIso(lastWeekEnd) },
    { label: 'Last 30 Days', start: d(-29), end: todayStr },
    { label: 'Last Month', start: lastMonthStart, end: lastMonthEnd },
    { label: 'Last 90 Days', start: d(-89), end: todayStr },
  ];
}

export default function Analytics() {
  const { user } = useAuth();
  const [selected, setSelected] = useState([]);
  const [campaignQuery, setCampaignQuery] = useState('');
  const [presets, setPresets] = useState(() => buildPresets(new Date()));
  const [activePreset, setActivePreset] = useState('Last 7 Days');
  const defaultRange = presets.find(p => p.label === 'Last 7 Days') || presets[0];
  const [startDate, setStartDate] = useState(defaultRange.start);
  const [endDate, setEndDate] = useState(defaultRange.end);
  const [options, setOptions] = useState(() => apiCache.get('/campaigns/options?limit=20') || []);
  const [error, setError] = useState(null);
  const [summary, setSummary] = useState(
    () => apiCache.get(`/analytics/summary?start_date=${defaultRange.start}&end_date=${defaultRange.end}`) || []
  );
  const [board, setBoard] = useState(
    () =>
      apiCache.get(
        `/analytics/campaigns?start_date=${defaultRange.start}&end_date=${defaultRange.end}&page=1&page_size=${BOARD_PAGE_SIZE}&sort=sent`
      ) || { items: [], total: 0, page: 1, page_size: BOARD_PAGE_SIZE }
  );
  const [boardPage, setBoardPage] = useState(1);
  const [boardSort, setBoardSort] = useState('sent');
  const [boardSearch, setBoardSearch] = useState('');
  const [boardQuery, setBoardQuery] = useState('');
  const [breakdown, setBreakdown] = useState(null);

  const [hideSeries, setHideSeries] = useState({
    sent: false,
    uniqueOpens: false,
    totalReplies: false,
    totalClicks: true,
  });
  const [zoomRange, setZoomRange] = useState({ start: 0, end: 0 });
  const activeChartIdxRef = useRef(null);
  const chartContainerRef = useRef(null);

  const selectedIds = useMemo(() => selected.map(c => String(c.id)), [selected]);
  const selectedKey = selectedIds.join(',');

  useEffect(() => {
    (async () => {
      try {
        const offsetData = await api.get('/settings/time-offset').catch(() => ({ time_offset_days: 0 }));
        const off = parseInt(offsetData.time_offset_days || 0, 10);
        const t = new Date();
        t.setDate(t.getDate() + off);
        const newPresets = buildPresets(t);
        setPresets(newPresets);
        const last7 = newPresets.find(p => p.label === 'Last 7 Days') || newPresets[0];
        setStartDate(last7.start);
        setEndDate(last7.end);
        setActivePreset('Last 7 Days');
      } catch (e) {
        setError('Failed to load analytics');
      }
    })();
  }, []);

  useEffect(() => {
    const timer = setTimeout(() => {
      const params = new URLSearchParams({ limit: '20' });
      if (campaignQuery.trim()) params.set('search', campaignQuery.trim());
      api.get(`/campaigns/options?${params}`)
        .then(rows => setOptions(rows))
        .catch(() => setOptions([]));
    }, 250);
    return () => clearTimeout(timer);
  }, [campaignQuery]);

  useEffect(() => {
    const timer = setTimeout(() => {
      setBoardQuery(boardSearch.trim());
      setBoardPage(1);
    }, 250);
    return () => clearTimeout(timer);
  }, [boardSearch]);

  useEffect(() => {
    if (!startDate || !endDate) return undefined;
    const controller = new AbortController();
    const params = new URLSearchParams({ start_date: startDate, end_date: endDate });
    selectedIds.forEach(id => params.append('campaign_id', id));
    api.get(`/analytics/summary?${params}`, { signal: controller.signal })
      .then(rows => { if (!controller.signal.aborted) setSummary(rows); })
      .catch(e => { if (e.name !== 'AbortError') setSummary([]); });
    api.get(`/analytics/breakdown?${params}`, { signal: controller.signal })
      .then(data => { if (!controller.signal.aborted) setBreakdown(data); })
      .catch(e => { if (e.name !== 'AbortError') setBreakdown(null); });
    return () => controller.abort();
  }, [startDate, endDate, selectedKey]);

  useEffect(() => {
    if (!startDate || !endDate) return undefined;
    const controller = new AbortController();
    const params = new URLSearchParams({
      start_date: startDate,
      end_date: endDate,
      page: String(boardPage),
      page_size: String(BOARD_PAGE_SIZE),
      sort: boardSort,
    });
    if (boardQuery) params.set('search', boardQuery);
    selectedIds.forEach(id => params.append('campaign_id', id));
    api.get(`/analytics/campaigns?${params}`, { signal: controller.signal })
      .then(data => { if (!controller.signal.aborted) setBoard(data); })
      .catch(e => {
        if (e.name !== 'AbortError') {
          setBoard({ items: [], total: 0, page: 1, page_size: BOARD_PAGE_SIZE });
        }
      });
    return () => controller.abort();
  }, [startDate, endDate, selectedKey, boardPage, boardSort, boardQuery]);

  const applyPreset = (preset) => {
    setActivePreset(preset.label);
    setStartDate(preset.start);
    setEndDate(preset.end);
  };

  const chartData = useMemo(() => {
    const dailyMap = {};
    summary.forEach(row => {
      const d = row.date;
      if (!dailyMap[d]) {
        dailyMap[d] = { date: d, sent: 0, totalOpens: 0, uniqueOpens: 0, totalReplies: 0, totalClicks: 0 };
      }
      dailyMap[d].sent += row.sent;
      dailyMap[d].totalOpens += row.total_opens;
      dailyMap[d].uniqueOpens += row.unique_opens ?? row.total_opens ?? 0;
      dailyMap[d].totalReplies += row.total_replies;
      dailyMap[d].totalClicks += row.total_clicks;
    });
    return fillDateRange(dailyMap, startDate, endDate);
  }, [summary, startDate, endDate]);

  const seriesList = [
    { key: 'sent', name: 'Sent', stroke: '#062056', fillId: 'gradSent' },
    { key: 'uniqueOpens', name: 'Opens', stroke: '#65a30d', fillId: 'gradUniqueOpens' },
    { key: 'totalReplies', name: 'Replies', stroke: '#10b981', fillId: 'gradReplies' },
    { key: 'totalClicks', name: 'Clicks', stroke: '#0ea5e9', fillId: 'gradTotalClicks' },
  ];

  useEffect(() => {
    setZoomRange({ start: 0, end: Math.max(0, chartData.length - 1) });
  }, [chartData]);

  useEffect(() => {
    const el = chartContainerRef.current;
    if (!el) return;
    const onWheel = (e) => {
      e.preventDefault();
      setZoomRange(prev => {
        const len = chartData.length;
        if (len <= 2) return prev;
        const windowSize = prev.end - prev.start + 1;
        const pivot = activeChartIdxRef.current ?? Math.floor((prev.start + prev.end) / 2);
        const factor = e.deltaY < 0 ? 0.75 : 1.35;
        const newSize = Math.max(3, Math.min(len, Math.round(windowSize * factor)));
        const pivotRatio = windowSize > 1 ? (pivot - prev.start) / (windowSize - 1) : 0.5;
        let newStart = Math.round(pivot - pivotRatio * (newSize - 1));
        let newEnd = newStart + newSize - 1;
        if (newStart < 0) { newStart = 0; newEnd = newSize - 1; }
        if (newEnd >= len) { newEnd = len - 1; newStart = Math.max(0, len - newSize); }
        return { start: newStart, end: newEnd };
      });
    };
    el.addEventListener('wheel', onWheel, { passive: false });
    return () => el.removeEventListener('wheel', onWheel);
  }, [chartData]);

  const displayData = chartData.slice(zoomRange.start, zoomRange.end + 1);
  const handleChartMouseMove = (state) => {
    if (state?.activeTooltipIndex != null) {
      activeChartIdxRef.current = zoomRange.start + state.activeTooltipIndex;
    }
  };

  const toggleSeries = key => {
    setHideSeries(prev => ({ ...prev, [key]: !prev[key] }));
  };

  const rangeSent = chartData.reduce((a, d) => a + d.sent, 0);
  const rangeTotalOpens = chartData.reduce((a, d) => a + (d.totalOpens || 0), 0);
  const rangeUniqueOpens = chartData.reduce((a, d) => a + (d.uniqueOpens || 0), 0);
  const rangeReplies = chartData.reduce((a, d) => a + d.totalReplies, 0);
  const rangeClicks = chartData.reduce((a, d) => a + d.totalClicks, 0);
  const openRateRange = rangeSent > 0 ? Math.round(((rangeUniqueOpens || rangeTotalOpens) / rangeSent) * 100) : 0;
  const replyRateRange = rangeSent > 0 ? Math.round((rangeReplies / rangeSent) * 100) : 0;
  const clickRateRange = rangeSent > 0 ? Math.round((rangeClicks / rangeSent) * 100) : 0;
  const hasChartActivity = rangeSent > 0 || rangeTotalOpens > 0 || rangeReplies > 0 || rangeClicks > 0;

  const formatXDate = (d) => {
    if (!d) return '';
    const dt = new Date(d + 'T00:00:00');
    if (Number.isNaN(dt.getTime())) return d;
    return dt.toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
  };

  const seriesTotals = {
    sent: rangeSent,
    uniqueOpens: rangeUniqueOpens || rangeTotalOpens,
    totalReplies: rangeReplies,
    totalClicks: rangeClicks,
  };

  const boardLastPage = Math.max(1, Math.ceil(board.total / BOARD_PAGE_SIZE));
  const firstName = (user?.full_name || user?.username || '').trim().split(/\s+/)[0];

  return (
    <div className="min-h-0 flex-1 overflow-y-auto px-4 sm:px-6 lg:px-8 pt-6 pb-20 space-y-6">
      {/* Contextual Command Header */}
      <div className="flex flex-col gap-4 xl:flex-row xl:items-center xl:justify-between animate-fade-up">
        <div className="space-y-1">
          <div className="inline-flex items-center gap-2 text-[11px] font-bold uppercase tracking-wider text-[#0B2F70]">
            <svg className="w-3.5 h-3.5 text-[#65a30d]" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.3" strokeLinecap="round" aria-hidden="true">
              <path d="M6.5 7v10M17.5 7v10M3 9v6M21 9v6M6.5 12h11" />
            </svg>
            <span>Your Sales Workout · Consistency Builds Pipeline</span>
          </div>
          <h1 className="text-2xl sm:text-[26px] font-extrabold tracking-tight text-[#062056]">
            {firstName ? `${firstName}'s Outreach Dashboard` : 'Analytics & Command Center'}
          </h1>
          <p className="text-sm text-slate-500">
            Track live delivery, prospect engagement, and campaign momentum across your active window.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          {/* Date range selector */}
          <div className="glass-card inline-flex flex-wrap items-center gap-1 rounded-xl p-1 shadow-sm">
            {presets.map(p => (
              <button
                key={p.label}
                type="button"
                onClick={() => applyPreset(p)}
                className={`px-2.5 py-1.5 text-xs font-semibold rounded-lg whitespace-nowrap transition-all duration-150 ${
                  activePreset === p.label
                    ? 'bg-[#062056] text-white shadow-sm'
                    : 'text-slate-600 hover:bg-slate-100 hover:text-[#062056]'
                }`}
              >
                {p.label}
              </button>
            ))}
            <button
              type="button"
              onClick={() => setActivePreset('custom')}
              className={`px-2.5 py-1.5 text-xs font-semibold rounded-lg whitespace-nowrap transition-all duration-150 ${
                activePreset === 'custom'
                  ? 'bg-[#062056] text-white shadow-sm'
                  : 'text-slate-600 hover:bg-slate-100 hover:text-[#062056]'
              }`}
            >
              Custom
            </button>
          </div>
        </div>
      </div>

      {/* Quick Next-Action Bar */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-slate-200/80 bg-white/75 backdrop-blur-sm px-4 py-3 animate-fade-up">
        <div className="flex flex-wrap items-center gap-2 text-xs text-slate-600">
          <span className="inline-flex items-center gap-1.5 rounded-full bg-lime-100 px-2.5 py-0.5 font-bold text-[#062056]">
            {board.total} Active {board.total === 1 ? 'Campaign' : 'Campaigns'}
          </span>
          <span className="text-slate-400">·</span>
          <span>Window: <strong className="text-[#062056]">{startDate}</strong> to <strong className="text-[#062056]">{endDate}</strong></span>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button as={Link} to="/inboxes" variant="outline" size="sm" className="gap-1.5">
            <RiMailLine className="text-sm text-[#0B2F70]" />
            <span>Inboxes</span>
          </Button>
          <Button as={Link} to="/unibox" variant="outline" size="sm" className="gap-1.5">
            <RiInboxLine className="text-sm text-emerald-600" />
            <span>Open Unibox</span>
          </Button>
          <Button as={Link} to="/campaigns/add" variant="lime" size="sm" className="gap-1.5">
            <RiAddLine className="text-sm" />
            <span>Launch Campaign</span>
          </Button>
        </div>
      </div>

      {error && (
        <div className="rounded-xl border border-rose-200 bg-rose-50/90 px-4 py-3 text-sm text-rose-700">
          {error}
        </div>
      )}

      {/* 4-column KPI bento grid with differentiated visual weight */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
        {/* Primary Navy Spotlight KPI */}
        <Card variant="navy" className="relative overflow-hidden animate-fade-up stagger-1 hover-lift">
          <div className="flex items-start justify-between gap-3">
            <div>
              <div className="text-[11px] font-bold uppercase tracking-wider text-slate-300">
                Total Sent
              </div>
              <div className="mt-2 text-3xl font-extrabold tracking-tight text-white tabular-nums">
                {rangeSent.toLocaleString()}
              </div>
              <div className="mt-1.5 text-xs text-slate-300">
                {rangeSent === 0 ? 'No sends in this range' : `${plural(rangeSent, 'email')} delivered`}
              </div>
            </div>
            <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-white/10 text-[#84F500] ring-1 ring-white/15">
              <RiSendPlaneLine className="text-xl" />
            </div>
          </div>
          <div className="mt-4 h-1.5 w-full rounded-full bg-white/10 overflow-hidden">
            <div className="h-full rounded-full bg-[#84F500]" style={{ width: rangeSent > 0 ? '100%' : '0%' }} />
          </div>
        </Card>

        {/* Open Rate KPI */}
        <Card variant="elevated" className="relative overflow-hidden animate-fade-up stagger-2 hover-lift">
          <div className="flex items-start justify-between gap-3">
            <div>
              <div className="text-[11px] font-bold uppercase tracking-wider text-slate-500">
                Open Rate
              </div>
              <div className="mt-2 text-3xl font-extrabold tracking-tight text-[#062056] tabular-nums">
                {openRateRange}%
              </div>
              <div className="mt-1.5 text-xs text-slate-500">
                {breakdown?.opens
                  ? `${plural(breakdown.opens.human_likely || 0, 'human-likely')} · ${plural(breakdown.opens.automated_or_proxy || 0, 'proxy/scanner')}`
                  : rangeUniqueOpens > 0
                  ? `${plural(rangeUniqueOpens, 'unique open')}`
                  : `${plural(rangeTotalOpens, 'total open')}`}
              </div>
            </div>
            <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-lime-100 text-[#4d7c0f]">
              <RiMailOpenLine className="text-xl" />
            </div>
          </div>
          <div className="mt-4 h-1.5 w-full rounded-full bg-slate-100 overflow-hidden">
            <div
              className="h-full rounded-full bg-gradient-to-r from-[#84F500] to-emerald-500 transition-all duration-300"
              style={{ width: `${Math.min(100, openRateRange)}%` }}
            />
          </div>
        </Card>

        {/* Reply Rate KPI */}
        <Card variant="elevated" className="relative overflow-hidden animate-fade-up stagger-3 hover-lift">
          <div className="flex items-start justify-between gap-3">
            <div>
              <div className="text-[11px] font-bold uppercase tracking-wider text-slate-500">
                Reply Rate
              </div>
              <div className="mt-2 text-3xl font-extrabold tracking-tight text-[#062056] tabular-nums">
                {replyRateRange}%
              </div>
              <div className="mt-1.5 text-xs text-slate-500">
                {plural(rangeReplies, 'reply', 'replies')} received
              </div>
            </div>
            <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-emerald-100 text-emerald-700">
              <RiChat3Line className="text-xl" />
            </div>
          </div>
          <div className="mt-4 h-1.5 w-full rounded-full bg-slate-100 overflow-hidden">
            <div
              className="h-full rounded-full bg-gradient-to-r from-emerald-500 to-teal-500 transition-all duration-300"
              style={{ width: `${Math.min(100, replyRateRange)}%` }}
            />
          </div>
        </Card>

        {/* Click Rate KPI */}
        <Card variant="elevated" className="relative overflow-hidden animate-fade-up stagger-4 hover-lift">
          <div className="flex items-start justify-between gap-3">
            <div>
              <div className="text-[11px] font-bold uppercase tracking-wider text-slate-500">
                Click Rate
              </div>
              <div className="mt-2 text-3xl font-extrabold tracking-tight text-[#062056] tabular-nums">
                {clickRateRange}%
              </div>
              <div className="mt-1.5 text-xs text-slate-500">
                {plural(rangeClicks, 'tracked click')}
              </div>
            </div>
            <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-sky-100 text-sky-700">
              <RiCursorLine className="text-xl" />
            </div>
          </div>
          <div className="mt-4 h-1.5 w-full rounded-full bg-slate-100 overflow-hidden">
            <div
              className="h-full rounded-full bg-gradient-to-r from-sky-500 to-[#0B2F70] transition-all duration-300"
              style={{ width: `${Math.min(100, clickRateRange)}%` }}
            />
          </div>
        </Card>
      </div>

      {/* Classification & Tracking Accuracy Breakdown */}
      {breakdown && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4 animate-fade-up stagger-2">
          <Card variant="default" className="p-4 border border-slate-200">
            <div className="flex items-center justify-between gap-2 mb-2.5">
              <h2 className="text-xs font-bold uppercase tracking-wider text-[#062056]">Reply Classification Breakdown</h2>
              <span className="text-[11px] font-medium text-slate-500">Primary Replies count Human Replies only</span>
            </div>
            <div className="flex flex-wrap gap-2 text-xs">
              <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-50 border border-emerald-200 px-2.5 py-1 font-semibold text-emerald-800">
                Human Replies: {breakdown.replies?.HUMAN_REPLY ?? 0}
              </span>
              <span className="inline-flex items-center gap-1.5 rounded-full bg-sky-50 border border-sky-200 px-2.5 py-1 font-semibold text-sky-800">
                Out of Office: {breakdown.replies?.OUT_OF_OFFICE ?? 0}
              </span>
              <span className="inline-flex items-center gap-1.5 rounded-full bg-slate-100 border border-slate-200 px-2.5 py-1 font-semibold text-slate-700">
                Automated Replies: {breakdown.replies?.AUTOMATED_REPLY ?? 0}
              </span>
              <span className="inline-flex items-center gap-1.5 rounded-full bg-rose-50 border border-rose-200 px-2.5 py-1 font-semibold text-rose-700">
                Bounces &amp; Failures: {(breakdown.replies?.BOUNCE ?? 0) + (breakdown.replies?.MAIL_BLOCKED ?? 0) + (breakdown.replies?.DELIVERY_FAILURE ?? 0)}
              </span>
              <span className="inline-flex items-center gap-1.5 rounded-full bg-amber-50 border border-amber-200 px-2.5 py-1 font-semibold text-amber-800">
                Unsubscribes: {breakdown.replies?.UNSUBSCRIBE ?? 0}
              </span>
            </div>
          </Card>
          <Card variant="default" className="p-4 border border-slate-200">
            <div className="flex items-center justify-between gap-2 mb-2.5">
              <h2 className="text-xs font-bold uppercase tracking-wider text-[#062056]">Open Tracking Accuracy</h2>
              <span className="text-[11px] font-medium text-slate-500">Sender &amp; preview loads excluded</span>
            </div>
            <div className="flex flex-wrap gap-2 text-xs mb-2">
              <span className="inline-flex items-center gap-1.5 rounded-full bg-lime-50 border border-lime-300 px-2.5 py-1 font-semibold text-[#062056]">
                Human-Likely Opens: {breakdown.opens?.human_likely ?? 0}
              </span>
              <span className="inline-flex items-center gap-1.5 rounded-full bg-amber-50 border border-amber-200 px-2.5 py-1 font-semibold text-amber-800">
                Automated / Proxy Opens: {breakdown.opens?.automated_or_proxy ?? 0}
              </span>
              <span className="inline-flex items-center gap-1.5 rounded-full bg-slate-100 border border-slate-200 px-2.5 py-1 font-semibold text-slate-700">
                Unknown Client: {breakdown.opens?.unknown ?? 0}
              </span>
            </div>
            <p className="text-[11px] text-slate-500 leading-relaxed">
              {breakdown.open_tracking_disclaimer}
            </p>
          </Card>
        </div>
      )}

      {activePreset === 'custom' && (
        <div className="glass-card inline-flex flex-wrap items-center gap-4 rounded-xl px-4 py-2.5 animate-fade-up">
          <label htmlFor="analytics-start-date" className="text-xs font-semibold text-slate-600 flex items-center gap-2">
            From <DatePicker value={startDate} onChange={v => { setStartDate(v); setActivePreset('custom'); }} />
          </label>
          <label htmlFor="analytics-end-date" className="text-xs font-semibold text-slate-600 flex items-center gap-2">
            To <DatePicker value={endDate} onChange={v => { setEndDate(v); setActivePreset('custom'); }} />
          </label>
        </div>
      )}

      {/* Simple, High-Clarity Outreach Performance Chart */}
      <Card variant="elevated" className="p-5 sm:p-6 animate-fade-up stagger-2">
        <div className="mb-4 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-[#062056]/10 text-[#062056]">
              <RiPulseLine className="text-lg" />
            </div>
            <div>
              <h2 className="text-sm font-bold text-[#062056]">Daily Outreach Trend</h2>
              <p className="text-[11px] text-slate-500">Sent emails vs. opens and replies · Click a badge to show/hide</p>
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            {seriesList.map(s => {
              const active = !hideSeries[s.key];
              return (
                <button
                  key={s.key}
                  type="button"
                  onClick={() => toggleSeries(s.key)}
                  className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-semibold transition-all ${
                    active
                      ? 'border-slate-200 bg-white text-[#062056] shadow-sm hover:border-slate-300'
                      : 'border-slate-200/80 bg-slate-50 text-slate-400 hover:text-slate-600'
                  }`}
                >
                  <span
                    className="inline-block w-2.5 h-2.5 rounded-full transition-opacity"
                    style={{ background: s.stroke, opacity: active ? 1 : 0.35 }}
                  />
                  <span>{s.name}</span>
                  <span className="font-mono text-[11px] opacity-75">({(seriesTotals[s.key] || 0).toLocaleString()})</span>
                </button>
              );
            })}
            {!hasChartActivity && (
              <span className="rounded-full bg-amber-50 border border-amber-200 px-2.5 py-0.5 text-[11px] font-medium text-amber-700">
                No activity in range
              </span>
            )}
          </div>
        </div>
        <div ref={chartContainerRef} className="w-full" style={{ height: 260, minWidth: 0 }}>
          <ResponsiveContainer width="100%" height={260} minWidth={0}>
            <ReAreaChart data={displayData} onMouseMove={handleChartMouseMove} margin={{ top: 10, right: 12, left: -16, bottom: 4 }}>
              <defs>
                <linearGradient id="gradSent" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="5%" stopColor="#062056" stopOpacity={0.18} />
                  <stop offset="95%" stopColor="#062056" stopOpacity={0} />
                </linearGradient>
                <linearGradient id="gradUniqueOpens" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="5%" stopColor="#84F500" stopOpacity={0.24} />
                  <stop offset="95%" stopColor="#84F500" stopOpacity={0} />
                </linearGradient>
                <linearGradient id="gradReplies" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="5%" stopColor="#10b981" stopOpacity={0.22} />
                  <stop offset="95%" stopColor="#10b981" stopOpacity={0} />
                </linearGradient>
                <linearGradient id="gradTotalClicks" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="5%" stopColor="#0ea5e9" stopOpacity={0.18} />
                  <stop offset="95%" stopColor="#0ea5e9" stopOpacity={0} />
                </linearGradient>
              </defs>
              <XAxis
                dataKey="date"
                tick={{ fontSize: 11, fill: '#64748b' }}
                tickFormatter={formatXDate}
                axisLine={false}
                tickLine={false}
              />
              <YAxis
                tick={{ fontSize: 11, fill: '#64748b' }}
                allowDecimals={false}
                axisLine={false}
                tickLine={false}
              />
              <Tooltip
                wrapperStyle={{ zIndex: 40 }}
                labelFormatter={formatXDate}
                contentStyle={{
                  backgroundColor: 'rgba(255, 255, 255, 0.98)',
                  backdropFilter: 'blur(10px)',
                  borderRadius: '12px',
                  border: '1px solid #e2e8f0',
                  boxShadow: '0 10px 25px -5px rgba(6, 32, 86, 0.14)',
                  fontSize: '12px',
                }}
              />
              <CartesianGrid strokeDasharray="3 3" stroke="#f1f5f9" vertical={false} />
              {seriesList.map(s => (
                <Area
                  key={s.key}
                  name={s.name}
                  type="monotone"
                  dataKey={s.key}
                  stroke={s.stroke}
                  strokeWidth={2.5}
                  fill={`url(#${s.fillId})`}
                  dot={false}
                  activeDot={{ r: 5, strokeWidth: 2, stroke: '#fff' }}
                  isAnimationActive={false}
                  hide={hideSeries[s.key]}
                />
              ))}
            </ReAreaChart>
          </ResponsiveContainer>
        </div>
      </Card>

      {/* Compact single-row filter toolbar */}
      <div className="rounded-2xl border border-slate-200/85 bg-white/90 px-4 py-3 shadow-sm space-y-2.5 animate-fade-up stagger-3">
        <div className="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2">
            <label htmlFor="analytics-campaign-search" className="sr-only">Search campaigns to include</label>
            <input
              id="analytics-campaign-search"
              name="campaignQuery"
              value={campaignQuery}
              onChange={e => setCampaignQuery(e.target.value)}
              placeholder="Find campaign to filter…"
              className="rounded-xl border border-slate-200 bg-slate-50/70 px-3 py-1.5 text-sm w-full sm:w-52 focus:bg-white focus:border-[#0B2F70] focus:outline-none focus:ring-2 focus:ring-[#0B2F70]/15"
            />
            <label htmlFor="analytics-campaign-select" className="sr-only">Add campaign filter</label>
            <select
              id="analytics-campaign-select"
              name="addCampaign"
              value=""
              onChange={e => {
                const id = e.target.value;
                const chosen = options.find(c => String(c.id) === id);
                if (chosen && !selectedIds.includes(id)) {
                  setSelected([...selected, { id: String(chosen.id), name: chosen.name }]);
                  setBoardPage(1);
                }
                setCampaignQuery('');
              }}
              className="rounded-xl border border-slate-200 bg-white px-3 py-1.5 text-sm w-full sm:w-48 focus:border-[#0B2F70] focus:outline-none focus:ring-2 focus:ring-[#0B2F70]/15"
            >
              <option value="">Filter by campaign…</option>
              {options
                .filter(c => !selectedIds.includes(String(c.id)))
                .map(c => (
                  <option key={c.id} value={c.id}>{c.name}</option>
                ))}
            </select>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <label htmlFor="analytics-board-search" className="sr-only">Filter campaign table</label>
            <input
              id="analytics-board-search"
              name="boardSearch"
              value={boardSearch}
              onChange={e => setBoardSearch(e.target.value)}
              placeholder="Filter table…"
              className="rounded-xl border border-slate-200 bg-slate-50/70 px-3 py-1.5 text-sm w-full sm:w-44 focus:bg-white focus:border-[#0B2F70] focus:outline-none focus:ring-2 focus:ring-[#0B2F70]/15"
            />
            <label htmlFor="analytics-board-sort" className="sr-only">Sort campaign table</label>
            <select
              id="analytics-board-sort"
              name="boardSort"
              value={boardSort}
              onChange={e => { setBoardSort(e.target.value); setBoardPage(1); }}
              className="rounded-xl border border-slate-200 bg-white px-3 py-1.5 text-sm w-full sm:w-36 focus:border-[#0B2F70] focus:outline-none focus:ring-2 focus:ring-[#0B2F70]/15"
            >
              <option value="sent">Most sent</option>
              <option value="replies">Most replies</option>
              <option value="clicks">Most clicks</option>
              <option value="name">Name (A–Z)</option>
            </select>
          </div>
        </div>
        {selected.length > 0 && (
          <div className="flex flex-wrap items-center gap-2 pt-1 border-t border-slate-100">
            <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">Filtered:</span>
            {selected.map(camp => (
              <span
                key={camp.id}
                className="inline-flex items-center gap-1.5 bg-[#062056]/8 text-[#062056] border border-[#062056]/15 rounded-full px-2.5 py-0.5 text-xs font-semibold"
              >
                {camp.name}
                <button
                  type="button"
                  aria-label={`Remove ${camp.name}`}
                  className="text-slate-400 hover:text-rose-600 transition-colors"
                  onClick={() => { setSelected(selected.filter(x => x.id !== camp.id)); setBoardPage(1); }}
                >
                  ×
                </button>
              </span>
            ))}
          </div>
        )}
      </div>

      {/* Campaign Breakdown Table */}
      {board.total === 0 ? (
        <Card variant="subtle" className="text-center py-10 space-y-2">
          <p className="text-sm font-semibold text-[#062056]">No campaign activity in this range</p>
          <p className="text-xs text-slate-500">Widen the date range above or launch a new sequence to populate campaign analytics.</p>
          <div className="pt-2">
            <Button as={Link} to="/campaigns/add" variant="default" size="sm">Create Campaign</Button>
          </div>
        </Card>
      ) : (
        <>
          <Card variant="elevated" className="overflow-x-auto p-0 animate-fade-up stagger-4">
            <table className="w-full table-auto border-collapse min-w-[780px]">
              <thead>
                <tr className="bg-slate-50/90 text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                  <th className="py-3.5 px-4 text-left">Campaign</th>
                  <th className="py-3.5 px-3 text-center">Leads</th>
                  <th className="py-3.5 px-3 text-center">Sent</th>
                  <th className="py-3.5 px-3 text-center">Pending</th>
                  <th className="py-3.5 px-3 text-center">Progress</th>
                  <th className="py-3.5 px-3 text-center">Replies</th>
                  <th className="py-3.5 px-3 text-center">Reply Rate</th>
                  <th className="py-3.5 px-3 text-center">Open Rate</th>
                  <th className="py-3.5 px-4 text-center">Click Rate</th>
                </tr>
              </thead>
              <tbody className="text-sm">
                {board.items.map(c => {
                  const sent = c.sent || 0;
                  const denom = (c.all_time_sent || 0) + (c.pending || 0);
                  const progress = denom > 0 ? Math.round(((c.all_time_sent || 0) / denom) * 100) : 0;
                  const replyRate = sent > 0 ? Math.round((c.replies || 0) / sent * 100) : 0;
                  const openRate = sent > 0 ? Math.round((c.total_opens || 0) / sent * 100) : 0;
                  const clickRate = sent > 0 ? Math.round((c.total_clicks || 0) / sent * 100) : 0;
                  return (
                    <tr key={c.campaign_id} className="hover:bg-slate-50/90 transition-colors">
                      <td className="py-3.5 px-4">
                        <Link
                          to={`/campaigns/${c.campaign_id}#analytics`}
                          className="inline-flex items-center gap-1 font-semibold text-[#062056] hover:text-[#0B2F70]"
                        >
                          <span>{c.campaign_name}</span>
                          <RiArrowRightUpLine className="text-xs text-slate-400" />
                        </Link>
                      </td>
                      <td className="py-3.5 px-3 text-center font-mono text-slate-600">{c.leads || 0}</td>
                      <td className="py-3.5 px-3 text-center font-mono font-bold text-[#062056]">{sent}</td>
                      <td className="py-3.5 px-3 text-center font-mono text-slate-500">{c.pending || 0}</td>
                      <td className="py-3.5 px-3 text-center">
                        <div className="bg-slate-200/80 h-2 rounded-full overflow-hidden mx-auto w-28">
                          <div className="bg-[#0B2F70] h-2 rounded-full transition-all duration-300" style={{ width: `${progress}%` }} />
                        </div>
                        <div className="text-[11px] font-semibold text-slate-600 mt-1">{progress}%</div>
                      </td>
                      <td className="py-3.5 px-3 text-center font-mono text-slate-700">{c.replies || 0}</td>
                      <td className="py-3.5 px-3 text-center">
                        <div className="bg-slate-200/80 h-2 rounded-full overflow-hidden mx-auto w-20">
                          <div className="bg-emerald-500 h-2 rounded-full transition-all duration-300" style={{ width: `${replyRate}%` }} />
                        </div>
                        <div className="text-[11px] font-semibold text-emerald-700 mt-1">{replyRate}%</div>
                      </td>
                      <td className="py-3.5 px-3 text-center">
                        <span className="inline-flex rounded-full bg-lime-100/80 px-2 py-0.5 text-xs font-bold text-[#062056]">
                          {openRate}%
                        </span>
                      </td>
                      <td className="py-3.5 px-4 text-center">
                        <span className="inline-flex rounded-full bg-sky-50 px-2 py-0.5 text-xs font-semibold text-sky-700">
                          {clickRate}%
                        </span>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </Card>

          {boardLastPage > 1 && (
            <div className="flex items-center justify-between pt-1">
              <span className="text-xs font-medium text-slate-500">
                Showing {(boardPage - 1) * BOARD_PAGE_SIZE + 1}–{Math.min(boardPage * BOARD_PAGE_SIZE, board.total)} of {board.total} campaigns
              </span>
              <div className="flex items-center gap-2">
                <Button variant="outline" size="sm" disabled={boardPage <= 1} onClick={() => setBoardPage(p => Math.max(1, p - 1))}>
                  Previous
                </Button>
                <Button variant="outline" size="sm" disabled={boardPage >= boardLastPage} onClick={() => setBoardPage(p => p + 1)}>
                  Next
                </Button>
              </div>
            </div>
          )}
        </>
      )}
    </div>
  );
}
