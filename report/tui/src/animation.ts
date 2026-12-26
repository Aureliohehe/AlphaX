import { useEffect, useState } from 'react';

/**
 * Low-overhead, width-stable spinner phase for active Agent/Tool indicators.
 * Returns 0 while idle so static builders and tests stay deterministic.
 */
export function useSpinnerFrame(active: boolean, intervalMs = 140): number {
  const [frame, setFrame] = useState(0);
  useEffect(() => {
    if (!active) {
      setFrame((current) => (current === 0 ? current : 0));
      return undefined;
    }
    const timer = setInterval(() => {
      setFrame((current) => (current + 1) % 4);
    }, intervalMs);
    return () => clearInterval(timer);
  }, [active, intervalMs]);
  return active ? frame : 0;
}
