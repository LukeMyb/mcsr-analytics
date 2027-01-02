import { useEffect, useRef, useState } from "react";
import { AlertCircle, CheckCircle2, RefreshCw, X } from "lucide-react";

export interface ToastMessage {
  readonly id: number;
  readonly msg: string;
  readonly isError: boolean;
}

interface StatusToastProps {
  readonly bgSyncing: boolean;
  readonly toast: ToastMessage | null;
  readonly autoDismissMs?: number;
  readonly onDismiss: () => void;
}

export function StatusToast({
  bgSyncing,
  toast,
  autoDismissMs = 3500,
  onDismiss,
}: StatusToastProps) {
  const [hovered, setHovered] = useState(false);
  const remainingRef = useRef(autoDismissMs);
  const startedAtRef = useRef<number | null>(null);
  const lastToastIdRef = useRef<number | null>(null);

  // Reset remaining duration whenever a new toast arrives
  if (toast?.id !== lastToastIdRef.current) {
    lastToastIdRef.current = toast?.id ?? null;
    remainingRef.current = autoDismissMs;
    startedAtRef.current = null;
  }

  useEffect(() => {
    setHovered(false);
  }, [toast?.id]);

  useEffect(() => {
    if (!toast || toast.isError) return;
    if (hovered) {
      if (startedAtRef.current !== null) {
        const elapsed = Date.now() - startedAtRef.current;
        remainingRef.current = Math.max(400, remainingRef.current - elapsed);
        startedAtRef.current = null;
      }
      return;
    }

    startedAtRef.current = Date.now();
    const timer = window.setTimeout(() => {
      onDismiss();
    }, remainingRef.current);

    return () => {
      window.clearTimeout(timer);
    };
  }, [toast, hovered, onDismiss]);

  if (!bgSyncing && !toast) {
    return null;
  }

  return (
    <div
      data-export-ignore
      aria-live="polite"
      aria-atomic="true"
      className="pointer-events-none fixed bottom-4 left-4 right-4 z-[60] flex flex-col items-end gap-2 sm:left-auto sm:max-w-sm"
    >
      {bgSyncing && (
        <div
          role="status"
          className="pointer-events-auto flex w-full items-center gap-2.5 rounded-lg border border-sky-500/40 bg-[#161b22]/95 px-3.5 py-2.5 text-xs text-sky-200 shadow-xl backdrop-blur sm:w-auto"
        >
          <RefreshCw className="h-3.5 w-3.5 shrink-0 animate-spin text-sky-400" />
          <span className="leading-snug">
            起動時のデータを同期しています...
          </span>
        </div>
      )}

      {toast && (
        <div
          role={toast.isError ? "alert" : "status"}
          onMouseEnter={() => setHovered(true)}
          onMouseLeave={() => setHovered(false)}
          className={`pointer-events-auto flex w-full items-start justify-between gap-2.5 rounded-lg border px-3.5 py-2.5 text-xs shadow-xl backdrop-blur sm:w-auto ${
            toast.isError
              ? "border-rose-500/50 bg-[#1d1419]/95 text-rose-200"
              : "border-emerald-500/40 bg-[#121d1a]/95 text-emerald-200"
          }`}
        >
          <div className="flex items-start gap-2">
            {toast.isError ? (
              <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-rose-400" />
            ) : (
              <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-400" />
            )}
            <span className="leading-snug">{toast.msg}</span>
          </div>
          <button
            type="button"
            aria-label="通知を閉じる"
            onClick={() => {
              setHovered(false);
              onDismiss();
            }}
            className="shrink-0 rounded p-0.5 text-current opacity-65 transition hover:opacity-100"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}
    </div>
  );
}
