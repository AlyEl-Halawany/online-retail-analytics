import { useEffect, useRef, useState, type RefObject } from 'react';

/**
 * Measure a container so a chart can be drawn in real pixels rather than a viewBox
 * that stretches its type. Charts that scale their text with the container end up with
 * 6px labels on a laptop and 22px labels on a monitor, which is not a design decision
 * anyone made.
 */
export function useMeasure<T extends HTMLElement>(
  fallbackWidth = 880,
): [RefObject<T | null>, number] {
  const ref = useRef<T>(null);
  const [width, setWidth] = useState(fallbackWidth);

  useEffect(() => {
    const node = ref.current;
    if (!node) return;
    const measure = () => {
      const next = node.getBoundingClientRect().width;
      if (next > 0) setWidth(next);
    };
    measure();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(measure);
    observer.observe(node);
    return () => observer.disconnect();
  }, []);

  return [ref, width];
}
