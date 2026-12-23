export default function PageSkeleton() {
  return (
    <div className="p-6 sm:p-8 max-w-6xl mx-auto w-full space-y-5 animate-pulse" aria-busy="true">
      <div className="flex items-center justify-between gap-4">
        <div className="space-y-2">
          <div className="h-6 w-44 rounded-lg bg-slate-200/80 dark:bg-gray-800" />
          <div className="h-3.5 w-64 rounded bg-slate-200/60 dark:bg-gray-800/70" />
        </div>
        <div className="h-9 w-28 rounded-xl bg-slate-200/80 dark:bg-gray-800" />
      </div>
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
        <div className="h-24 rounded-2xl bg-slate-200/70 dark:bg-gray-800/80" />
        <div className="h-24 rounded-2xl bg-slate-200/70 dark:bg-gray-800/80" />
        <div className="h-24 rounded-2xl bg-slate-200/70 dark:bg-gray-800/80" />
      </div>
      <div className="h-64 rounded-2xl bg-slate-200/60 dark:bg-gray-800/70" />
    </div>
  );
}
