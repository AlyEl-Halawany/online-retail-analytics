import type { ReactNode } from 'react';
import { ApiError } from '@/api/contract';
import { Rule } from '@/components/Primitives/Primitives';
import styles from './RouteFrame.module.css';

export function RouteHeader({
  kicker,
  title,
  description,
  meta,
  actions,
}: {
  kicker: string;
  title: string;
  description?: ReactNode;
  meta?: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <header className={styles.header}>
      <div className={styles.headerMain}>
        <span className="label" data-testid="route-kicker">
          {kicker}
        </span>
        <h1 className={styles.title} data-testid="route-title">
          {title}
        </h1>
        {description && <p className={styles.description}>{description}</p>}
      </div>
      {(meta || actions) && (
        <div className={styles.headerAside}>
          {meta && <div className={styles.meta}>{meta}</div>}
          {actions && <div className={styles.actions}>{actions}</div>}
        </div>
      )}
    </header>
  );
}

export function RouteFrame({
  kicker,
  title,
  description,
  meta,
  actions,
  children,
  testId,
}: {
  kicker: string;
  title: string;
  description?: ReactNode;
  meta?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  testId?: string;
}) {
  return (
    <div className={styles.frame} data-testid={testId}>
      <RouteHeader
        kicker={kicker}
        title={title}
        description={description}
        meta={meta}
        actions={actions}
      />
      <Rule strong />
      <div className={styles.body}>{children}</div>
    </div>
  );
}

export type LoadingShape = 'table' | 'chart' | 'list' | 'split' | 'brief';

function Shimmer({ width, height = 10 }: { width: string; height?: number }) {
  return <span className={styles.shimmer} style={{ width, height }} aria-hidden="true" />;
}

/**
 * A loading state per route, shaped like the thing that is coming. A spinner tells a
 * user nothing; a skeleton tells them where to look when the data lands, and it stops
 * the page jumping when it does.
 */
export function RouteLoading({
  kicker,
  title,
  shape,
  rows = 9,
}: {
  kicker: string;
  title: string;
  shape: LoadingShape;
  rows?: number;
}) {
  return (
    <div className={styles.frame} aria-busy="true" aria-live="polite" data-testid="route-loading">
      <RouteHeader
        kicker={kicker}
        title={title}
        description={<Shimmer width="min(52ch, 80%)" />}
      />
      <Rule strong />
      <div className={styles.body}>
        <p className="sr-only">Loading {title.toLowerCase()}.</p>
        {shape === 'table' && (
          <div className={styles.skeletonTable}>
            <div className={styles.skeletonHead}>
              {[18, 12, 10, 10, 14, 9].map((w, i) => (
                <Shimmer key={i} width={`${w}%`} height={8} />
              ))}
            </div>
            {Array.from({ length: rows }).map((_, row) => (
              <div className={styles.skeletonRow} key={row}>
                {[22, 14, 11, 11, 16, 10].map((w, i) => (
                  <Shimmer key={i} width={`${w}%`} height={9} />
                ))}
              </div>
            ))}
          </div>
        )}
        {shape === 'chart' && (
          <div className={styles.skeletonChart}>
            <div className={styles.skeletonAxis}>
              {[70, 52, 44, 36, 28].map((h, i) => (
                <span key={i} className={styles.skeletonBar} style={{ height: `${h}%` }} />
              ))}
            </div>
            <div className={styles.skeletonLegend}>
              {[60, 90, 70, 110, 84].map((w, i) => (
                <Shimmer key={i} width={`${w}px`} height={8} />
              ))}
            </div>
          </div>
        )}
        {shape === 'list' && (
          <div className={styles.skeletonList}>
            {Array.from({ length: rows }).map((_, i) => (
              <div className={styles.skeletonListRow} key={i}>
                <Shimmer width={`${18 + ((i * 7) % 22)}%`} height={9} />
                <Shimmer width="34%" height={9} />
              </div>
            ))}
          </div>
        )}
        {shape === 'split' && (
          <div className={styles.skeletonSplit}>
            <div className={styles.skeletonCol}>
              {Array.from({ length: rows }).map((_, i) => (
                <Shimmer key={i} width={`${40 + ((i * 11) % 50)}%`} height={9} />
              ))}
            </div>
            <div className={styles.skeletonCol}>
              {Array.from({ length: Math.ceil(rows / 2) }).map((_, i) => (
                <Shimmer key={i} width={`${50 + ((i * 13) % 40)}%`} height={9} />
              ))}
            </div>
          </div>
        )}
        {shape === 'brief' && (
          <div className={styles.skeletonBrief}>
            <Shimmer width="min(34ch, 70%)" height={26} />
            <Shimmer width="min(62ch, 90%)" height={11} />
            <div className={styles.skeletonList}>
              {Array.from({ length: 4 }).map((_, i) => (
                <div className={styles.skeletonListRow} key={i}>
                  <Shimmer width={`${24 + ((i * 9) % 20)}%`} height={9} />
                  <Shimmer width="22%" height={9} />
                </div>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

export function RouteError({
  kicker,
  title,
  error,
  onRetry,
}: {
  kicker: string;
  title: string;
  error: ApiError;
  onRetry: () => void;
}) {
  const isOffline = error.code === 'offline';
  return (
    <div className={styles.frame} data-testid="route-error">
      <RouteHeader kicker={kicker} title={title} />
      <Rule strong />
      <div className={styles.body}>
        <div className={styles.errorBox} role="alert">
          <span className="label">{isOffline ? 'Service unavailable' : 'Request failed'}</span>
          <p className={styles.errorMessage}>{error.message}</p>
          <p className={styles.errorMeta}>
            {error.status} · {error.code}
            {isOffline
              ? ' · nothing on this screen is current, so nothing is shown'
              : ' · the last good response is not being displayed as if it were current'}
          </p>
          <button type="button" className={styles.retry} onClick={onRetry} data-testid="retry">
            Try again
          </button>
        </div>
      </div>
    </div>
  );
}
