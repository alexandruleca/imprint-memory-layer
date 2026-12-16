import { useEffect } from "react";

/** Settings are read once. While a choice is being made ready, such as a
 * model that downloads, read them again until it is. */
export function useWhileWorking(working: boolean, refresh: () => Promise<void>) {
  useEffect(() => {
    if (!working) return;
    const timer = setInterval(() => {
      if (document.visibilityState === "visible") void refresh();
    }, 2000);
    return () => clearInterval(timer);
  }, [working, refresh]);
}
