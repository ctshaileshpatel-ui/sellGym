import { createContext, useContext, useState, useCallback, useEffect } from 'react';
import { RiQuestionLine } from 'react-icons/ri';
import { Button } from '../components/ui/Button';

const ConfirmContext = createContext(null);

export function ConfirmProvider({ children }) {
  const [dialog, setDialog] = useState({ visible: false, message: '', resolve: null });

  const confirm = useCallback((message) => {
    return new Promise((res) => {
      setDialog({ visible: true, message, resolve: res });
    });
  }, []);

  const handleResult = (result) => {
    if (dialog.resolve) dialog.resolve(result);
    setDialog({ visible: false, message: '', resolve: null });
  };

  useEffect(() => {
    if (!dialog.visible) return;
    const onKey = (e) => { if (e.key === 'Escape') handleResult(false); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [dialog.visible]); // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <ConfirmContext.Provider value={confirm}>
      {children}
      {dialog.visible && (
        <div
          className="fixed inset-0 bg-slate-950/50 backdrop-blur-sm flex items-center justify-center z-[75] p-4"
          role="dialog"
          aria-modal="true"
        >
          <div
            data-darkreader-ignore
            className="p-6 rounded-2xl border border-slate-200 shadow-2xl w-full max-w-sm mx-auto animate-in"
            style={{ backgroundColor: 'white' }}
          >
            <div className="flex items-start gap-3 mb-5">
              <div className="h-9 w-9 rounded-xl bg-[#062056]/10 text-[#062056] flex items-center justify-center shrink-0">
                <RiQuestionLine size={20} />
              </div>
              <p className="text-sm font-medium leading-relaxed break-words text-slate-800 pt-1">
                {dialog.message}
              </p>
            </div>
            <div className="flex justify-end gap-2">
              <Button variant="outline" size="sm" onClick={() => handleResult(false)}>
                Cancel
              </Button>
              <Button variant="default" size="sm" onClick={() => handleResult(true)}>
                Confirm
              </Button>
            </div>
          </div>
        </div>
      )}
    </ConfirmContext.Provider>
  );
}

export function useConfirm() {
  const confirm = useContext(ConfirmContext);
  if (!confirm) throw new Error('useConfirm must be used within ConfirmProvider');
  return confirm;
}
