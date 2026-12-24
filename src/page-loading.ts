import { createContext, useContext, useLayoutEffect } from "react";

export const PageLoadingContext = createContext<(() => () => void) | null>(null);

export function usePageLoading(loading: boolean) {
  const register = useContext(PageLoadingContext);
  useLayoutEffect(() => {
    if (loading) return register?.();
  }, [loading, register]);
}

// The curtain clears aria-busy after its fade. Reduced motion skips it entirely.
export function onPageIdle(task: () => void) {
  const content = document.getElementById("content");
  let cancel: (() => void) | undefined;
  const schedule = () => {
    if (content?.getAttribute("aria-busy") === "true") return;
    observer.disconnect();
    if (typeof window.requestIdleCallback === "function") {
      const id = window.requestIdleCallback(task, { timeout: 1500 });
      cancel = () => window.cancelIdleCallback(id);
    } else {
      const id = window.setTimeout(task, 0);
      cancel = () => window.clearTimeout(id);
    }
  };
  const observer = new MutationObserver(schedule);
  if (content) observer.observe(content, { attributeFilter: ["aria-busy"] });
  schedule();
  return () => { observer.disconnect(); cancel?.(); };
}
