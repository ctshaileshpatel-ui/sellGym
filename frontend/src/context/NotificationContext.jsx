import { createContext, useContext, useState, useCallback } from 'react';
import { RiCheckboxCircleLine, RiErrorWarningLine, RiInformationLine, RiCloseLine } from 'react-icons/ri';

const NotificationContext = createContext(null);

export function NotificationProvider({ children }) {
  const [notes, setNotes] = useState([]);
  const dismiss = useCallback((id) => {
    setNotes(n => n.filter(x => x.id !== id));
  }, []);
  const add = useCallback((note) => {
    const id = Date.now() + Math.random();
    setNotes(n => [...n, { id, ...note }]);
    setTimeout(() => setNotes(n => n.filter(x => x.id !== id)), note.duration || 4200);
  }, []);
  return (
    <NotificationContext.Provider value={add}>
      {children}
      <div className="fixed top-4 right-4 space-y-2 z-[70] max-w-sm w-full pointer-events-none px-4 sm:px-0">
        {notes.map(n => {
          const isErr = n.type === 'error';
          const isInfo = n.type === 'info';
          const Icon = isErr ? RiErrorWarningLine : isInfo ? RiInformationLine : RiCheckboxCircleLine;
          const cls = isErr
            ? 'bg-rose-600 text-white border-rose-500'
            : isInfo
              ? 'bg-[#062056] text-white border-[#0B2F70]'
              : 'bg-emerald-600 text-white border-emerald-500';
          return (
            <div
              key={n.id}
              role="status"
              className={`pointer-events-auto flex items-start gap-2.5 px-4 py-3 rounded-xl border shadow-xl text-sm font-medium animate-fade-up ${cls}`}
            >
              <Icon className="text-lg shrink-0 mt-0.5" />
              <span className="flex-1 leading-snug">{n.message}</span>
              <button
                type="button"
                onClick={() => dismiss(n.id)}
                aria-label="Dismiss notification"
                className="text-white/80 hover:text-white p-0.5 rounded shrink-0"
              >
                <RiCloseLine size={16} />
              </button>
            </div>
          );
        })}
      </div>
    </NotificationContext.Provider>
  );
}

export function useNotify() {
  const add = useContext(NotificationContext);
  if (!add) throw new Error('useNotify must be used within NotificationProvider');
  return add;
}
