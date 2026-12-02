import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";

const AnnouncementContext = createContext<(text: string) => void>(() => {});

export function Announcements({ children }: { children: ReactNode }) {
  const [message, setMessage] = useState<{ text: string; revision: number }>();
  const pending = useRef<string[]>([]);
  const announce = useCallback((text: string) => {
    pending.current.push(text);
    if (pending.current.length > 1) return;
    queueMicrotask(() => {
      const text = [...new Set(pending.current)].join(" ");
      pending.current = [];
      setMessage((previous) => ({ text, revision: (previous?.revision ?? 0) + 1 }));
    });
  }, []);

  return <AnnouncementContext.Provider value={announce}>
    <div className="visually-hidden" aria-live="polite" aria-atomic="true">
      {message && <span key={message.revision}>{message.text}</span>}
    </div>
    {children}
  </AnnouncementContext.Provider>;
}

export function useAnnounce() {
  return useContext(AnnouncementContext);
}

export function useAnnouncement(text: string | undefined) {
  const announce = useAnnounce();
  useEffect(() => {
    if (text) announce(text);
  }, [announce, text]);
}
