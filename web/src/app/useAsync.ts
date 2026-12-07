import { useCallback, useEffect, useRef, useState } from 'react';
import { ApiError } from '@/api/contract';

export interface AsyncState<T> {
  status: 'loading' | 'ready' | 'error';
  data: T | null;
  error: ApiError | null;
  /** True while a refetch is in flight over data that is already on screen. */
  refreshing: boolean;
  reload: () => void;
}

/**
 * One data hook for every route. The three states are named, never inferred, because
 * "data is null" and "the request failed" are different screens and the product must
 * never show an empty table when it means an error.
 */
export function useAsync<T>(loader: () => Promise<T>, deps: readonly unknown[]): AsyncState<T> {
  const [status, setStatus] = useState<'loading' | 'ready' | 'error'>('loading');
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [nonce, setNonce] = useState(0);
  const loaderRef = useRef(loader);
  loaderRef.current = loader;
  const hasData = useRef(false);
  hasData.current = data !== null;

  useEffect(() => {
    let cancelled = false;
    if (hasData.current) setRefreshing(true);
    else setStatus('loading');
    loaderRef
      .current()
      .then((result) => {
        if (cancelled) return;
        setData(result);
        setError(null);
        setStatus('ready');
      })
      .catch((cause: unknown) => {
        if (cancelled) return;
        setError(cause instanceof ApiError ? cause : new ApiError(0, 'unknown', String(cause)));
        setStatus('error');
      })
      .finally(() => {
        if (!cancelled) setRefreshing(false);
      });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, nonce]);

  const reload = useCallback(() => setNonce((n) => n + 1), []);
  return { status, data, error, refreshing, reload };
}
