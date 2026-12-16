import { useEffect, useState, type RefObject } from "react";

/** Whether the element is in view or close to it, so that only nearby previews run. */
export function useNear(box: RefObject<Element | null>) {
  const [near, setNear] = useState(false);
  useEffect(() => {
    const observer = new IntersectionObserver(([entry]) => setNear(entry.isIntersecting), { rootMargin: "160px" });
    observer.observe(box.current!);
    return () => observer.disconnect();
  }, [box]);
  return near;
}
