import { useEffect, useState } from "react";

function createClientId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}

/**
 * Maintains an SSE session with the local backend so that:
 * 1. Closing all browser tabs cleanly shuts down the server (--exit-on-close).
 * 2. Closing the server / console window detects disconnect, attempts window.close(),
 *    and exposes `serverDisconnected` for a clear status overlay if the browser blocks auto-close.
 */
export function useServerSession(): { readonly serverDisconnected: boolean } {
  const [serverDisconnected, setServerDisconnected] = useState(false);

  useEffect(() => {
    if (typeof EventSource === "undefined") {
      return;
    }

    const clientId = createClientId();
    const encodedClientId = encodeURIComponent(clientId);
    let eventSource: EventSource | null = null;
    let isDisabled = false;
    let isAutoExitEnabled = false;
    let closeNotified = false;
    let disconnectCheckTimer: number | null = null;

    const clearDisconnectCheck = () => {
      if (disconnectCheckTimer !== null) {
        window.clearTimeout(disconnectCheckTimer);
        disconnectCheckTimer = null;
      }
    };

    const closeConnection = () => {
      clearDisconnectCheck();
      if (eventSource) {
        eventSource.close();
        eventSource = null;
      }
    };

    const handleServerStopped = () => {
      if (closeNotified) return;
      isDisabled = true;
      closeConnection();
      setServerDisconnected(true);
      try {
        window.close();
      } catch {
        // Browsers may block window.close() on tabs not opened by JS
      }
    };

    const sendPong = () => {
      if (!isAutoExitEnabled || isDisabled) return;
      void fetch(`/api/session/pong?clientId=${encodedClientId}`, {
        method: "POST",
        keepalive: true,
      }).catch(() => undefined);
    };

    const notifyClose = () => {
      if (!isAutoExitEnabled || isDisabled || closeNotified) return;
      closeNotified = true;
      const url = `/api/session/close?clientId=${encodedClientId}`;
      const sent =
        typeof navigator !== "undefined" &&
        typeof navigator.sendBeacon === "function" &&
        navigator.sendBeacon(url);
      if (!sent) {
        void fetch(url, {
          method: "POST",
          keepalive: true,
        }).catch(() => undefined);
      }
    };

    const connect = () => {
      if (isDisabled || eventSource) return;

      const es = new EventSource(`/api/session?clientId=${encodedClientId}`);
      eventSource = es;

      es.onmessage = (event) => {
        clearDisconnectCheck();
        try {
          const parsed = JSON.parse(event.data) as { autoExit?: boolean };
          if (parsed.autoExit === false) {
            isDisabled = true;
            closeConnection();
            return;
          }
          if (parsed.autoExit === true) {
            isAutoExitEnabled = true;
            closeNotified = false;
            setServerDisconnected(false);
          }
        } catch {
          // Ignore malformed messages
        }
      };

      es.addEventListener("ping", () => {
        clearDisconnectCheck();
        sendPong();
      });

      es.addEventListener("shutdown", () => {
        handleServerStopped();
      });

      es.onerror = () => {
        if (!isAutoExitEnabled || isDisabled || closeNotified) return;
        if (disconnectCheckTimer !== null) return;
        disconnectCheckTimer = window.setTimeout(() => {
          disconnectCheckTimer = null;
          if (isDisabled || closeNotified) return;
          void fetch("/api/health", { cache: "no-store" })
            .then((res) => {
              if (!res.ok) handleServerStopped();
            })
            .catch(() => {
              handleServerStopped();
            });
        }, 900);
      };
    };

    const handleBeforeUnload = () => {
      notifyClose();
    };

    const handlePageHide = () => {
      notifyClose();
      closeConnection();
    };

    const handlePageShow = (event: PageTransitionEvent) => {
      if (event.persisted) {
        closeNotified = false;
        isDisabled = false;
        connect();
      }
    };

    connect();
    window.addEventListener("beforeunload", handleBeforeUnload);
    window.addEventListener("pagehide", handlePageHide);
    window.addEventListener("pageshow", handlePageShow);

    return () => {
      window.removeEventListener("beforeunload", handleBeforeUnload);
      window.removeEventListener("pagehide", handlePageHide);
      window.removeEventListener("pageshow", handlePageShow);
      notifyClose();
      closeConnection();
    };
  }, []);

  return { serverDisconnected };
}
