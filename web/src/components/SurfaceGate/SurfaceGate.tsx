import { useEffect, useState, type ReactNode } from 'react';
import { surfaceStates } from '@/api/client';
import { surfaceState, type SurfaceId, type SurfaceState } from '@/api/capabilities';
import { ApiError } from '@/api/contract';
import { RouteError, RouteLoading } from '@/components/RouteFrame/RouteFrame';
import { Note } from '@/components/Primitives/Primitives';

/**
 * THE GATE.
 *
 * A screen renders only when the configured backend serves the endpoints it needs. With the
 * mock, every surface is available and this renders its children untouched, so a reviewer
 * with no database sees the whole product. Against a service, a screen whose endpoint is not
 * there says which endpoint is missing and what the screen would have shown, rather than
 * falling back to fixtures beside live numbers.
 *
 * The registry in `api/capabilities.ts` is the list; this component is only the door.
 */
export function SurfaceGate({
  id,
  kicker,
  title,
  children,
}: {
  id: SurfaceId;
  kicker: string;
  title: string;
  children: ReactNode;
}) {
  const [state, setState] = useState<SurfaceState | null>(null);
  const [failure, setFailure] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    surfaceStates
      .then((states) => {
        if (alive) setState(surfaceState(states, id));
      })
      .catch((cause: unknown) => {
        if (alive) setFailure(cause instanceof Error ? cause.message : String(cause));
      });
    return () => {
      alive = false;
    };
  }, [id]);

  if (failure) {
    return (
      <RouteError
        kicker={kicker}
        title={title}
        error={new ApiError(503, 'probe-failed', failure)}
        onRetry={() => window.location.reload()}
      />
    );
  }

  if (!state) return <RouteLoading kicker={kicker} title={title} shape="table" />;

  if (state.state === 'available') return <>{children}</>;

  if (state.state === 'degraded') {
    return (
      <>
        <Note title="This screen answered with an error" tone="warn">
          {state.problems.map((problem) => `${problem.endpoint} returned ${problem.status}: ${problem.detail}`).join(' ')}
        </Note>
        {children}
      </>
    );
  }

  return (
    <RouteError
      kicker={kicker}
      title={title}
      error={
        new ApiError(
          501,
          'surface-unavailable',
          `${state.surface.interim} This service does not serve ${state.missing.join(', ') || 'the endpoints this screen needs'}.`,
        )
      }
      onRetry={() => window.location.reload()}
    />
  );
}
