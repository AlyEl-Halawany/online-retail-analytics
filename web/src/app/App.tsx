import { Component, lazy, Suspense, useState, type ErrorInfo, type ReactNode } from 'react';
import { Navigate, Route, Routes, useLocation } from 'react-router-dom';
import { api } from '@/api/client';
import { ApiError, type Role } from '@/api/contract';
import { useAsync } from '@/app/useAsync';
import { SessionProvider } from '@/app/session';
import { homeFor } from '@/app/nav';
import { ThemeProvider } from '@/app/theme';
import { CommandBar } from '@/components/CommandBar/CommandBar';
import { FieldPane } from '@/components/FieldPane/FieldPane';
import { PageTabs } from '@/components/PageTabs/PageTabs';
import { RouteError, RouteLoading } from '@/components/RouteFrame/RouteFrame';
import { Note } from '@/components/Primitives/Primitives';
import { SurfaceGate } from '@/components/SurfaceGate/SurfaceGate';
import styles from './App.module.css';

/**
 * Route-level code splitting. Each screen is its own chunk, so an executive opening the
 * budget brief does not download the customer table's keyboard handling or the cohort
 * geometry. The Suspense fallback is a designed skeleton per route shape rather than a
 * spinner in the middle of the page: a spinner tells a user nothing except that something
 * is happening, while a skeleton tells them what is about to arrive and where.
 */
const SegmentsRoute = lazy(() =>
  import('@/routes/Segments/Segments').then((m) => ({ default: m.SegmentsRoute })),
);
const CustomerListRoute = lazy(() =>
  import('@/routes/Customers/Customers').then((m) => ({ default: m.CustomerListRoute })),
);
const CustomerDetailRoute = lazy(() =>
  import('@/routes/Customers/Customers').then((m) => ({ default: m.CustomerDetailRoute })),
);
const AudiencesRoute = lazy(() =>
  import('@/routes/Audiences/Audiences').then((m) => ({ default: m.AudiencesRoute })),
);
const AudienceDetailRoute = lazy(() =>
  import('@/routes/Audiences/Audiences').then((m) => ({ default: m.AudienceDetailRoute })),
);
const SimulateRoute = lazy(() =>
  import('@/routes/Simulate/Simulate').then((m) => ({ default: m.SimulateRoute })),
);
const WatchlistRoute = lazy(() =>
  import('@/routes/Watchlist/Watchlist').then((m) => ({ default: m.WatchlistRoute })),
);
const ExecutiveRoute = lazy(() =>
  import('@/routes/Executive/Executive').then((m) => ({ default: m.ExecutiveRoute })),
);
const HealthRoute = lazy(() =>
  import('@/routes/Health/Health').then((m) => ({ default: m.HealthRoute })),
);
const AdminRoute = lazy(() =>
  import('@/routes/Admin/Admin').then((m) => ({ default: m.AdminRoute })),
);

/** A route that threw while rendering should not take the command bar with it. */
class Boundary extends Component<{ children: ReactNode }, { error: Error | null }> {
  override state: { error: Error | null } = { error: null };

  static getDerivedStateFromError(error: Error) {
    return { error };
  }

  override componentDidCatch(error: Error, info: ErrorInfo) {
    // A real build reports this to the error tracker with the route and the run id.
    console.error('route render failed', error, info.componentStack);
  }

  override render() {
    if (this.state.error) {
      return (
        <RouteError
          kicker="ERROR"
          title="This screen failed to render"
          error={new ApiError(500, 'render', this.state.error.message)}
          onRetry={() => this.setState({ error: null })}
        />
      );
    }
    return this.props.children;
  }
}

function Loading({ role }: { role: Role }) {
  const location = useLocation();
  const shape = location.pathname.startsWith('/customers/')
    ? 'split'
    : location.pathname.startsWith('/executive')
      ? 'brief'
      : location.pathname.startsWith('/audiences')
        ? 'list'
        : location.pathname.startsWith('/segments')
          ? 'chart'
          : 'table';
  return <RouteLoading kicker="LOADING" title={homeFor(role) === location.pathname ? 'Home' : 'Screen'} shape={shape} />;
}

export function App() {
  const bootstrap = useAsync(() => api.getSession(), []);
  const [role, setRole] = useState<Role | null>(null);

  const activeRole = role ?? bootstrap.data?.user.role ?? 'analyst';

  const changeRole = (next: Role) => {
    setRole(next);
    // The mock persists the choice; a real backend would re-scope the session and the
    // next request would come back with a different DataScope.
    void api.setRole(next).catch(() => undefined);
  };

  return (
    <ThemeProvider>
      <div className={styles.app}>
        <a href="#main" className="skip-link">
          Skip to content
        </a>

        {bootstrap.status === 'loading' && (
          <div className={styles.boot} data-testid="boot">
            <span className={styles.bootMark}>RETAIL INTELLIGENCE</span>
            <span className={styles.bootNote}>loading session and scoring basis…</span>
          </div>
        )}

        {bootstrap.status === 'error' && bootstrap.error && (
          <div className={styles.boot}>
            <Note title="The session could not be loaded" tone="bad">
              {bootstrap.error.message}
            </Note>
            <button type="button" className={styles.bootRetry} onClick={bootstrap.reload}>
              Try again
            </button>
          </div>
        )}

        {bootstrap.data && (
          <SessionProvider session={bootstrap.data} role={activeRole}>
            <CommandBar
              role={activeRole}
              onRoleChange={changeRole}
              scope={bootstrap.data.scope}
              basis={bootstrap.data.basis}
              user={bootstrap.data.user.name}
            />
            <div className={styles.body}>
              <FieldPane role={activeRole} />
              <main id="main" className={styles.main} tabIndex={-1}>
                <Boundary>
                  <Suspense fallback={<Loading role={activeRole} />}>
                    <Routes>
                      <Route path="/" element={<Navigate to={homeFor(activeRole)} replace />} />
                      <Route
                        path="/segments"
                        element={
                          <SurfaceGate id="segments" kicker="SEGMENTS" title="Segment explorer">
                            <SegmentsRoute />
                          </SurfaceGate>
                        }
                      />
                      <Route
                        path="/customers"
                        element={
                          <SurfaceGate id="customers" kicker="CUSTOMERS" title="Customer book">
                            <CustomerListRoute />
                          </SurfaceGate>
                        }
                      />
                      <Route
                        path="/customers/:id"
                        element={
                          <SurfaceGate id="customers" kicker="CUSTOMERS" title="Customer">
                            <CustomerDetailRoute />
                          </SurfaceGate>
                        }
                      />
                      <Route
                        path="/audiences"
                        element={
                          <SurfaceGate id="audiences" kicker="AUDIENCES" title="Saved audiences">
                            <AudiencesRoute />
                          </SurfaceGate>
                        }
                      />
                      <Route
                        path="/audiences/:id"
                        element={
                          <SurfaceGate id="audiences" kicker="AUDIENCES" title="Audience">
                            <AudienceDetailRoute />
                          </SurfaceGate>
                        }
                      />
                      <Route
                        path="/simulate"
                        element={
                          <SurfaceGate id="simulate" kicker="SIMULATION" title="Campaign simulation">
                            <SimulateRoute />
                          </SurfaceGate>
                        }
                      />
                      <Route
                        path="/watchlist"
                        element={
                          <SurfaceGate id="watchlist" kicker="WATCHLIST" title="Watchlist and alerts">
                            <WatchlistRoute />
                          </SurfaceGate>
                        }
                      />
                      <Route
                        path="/executive"
                        element={
                          <SurfaceGate id="executive" kicker="EXECUTIVE" title="Retention budget">
                            <ExecutiveRoute />
                          </SurfaceGate>
                        }
                      />
                      <Route
                        path="/health"
                        element={
                          <SurfaceGate id="health" kicker="HEALTH" title="Data and model health">
                            <HealthRoute />
                          </SurfaceGate>
                        }
                      />
                      <Route
                        path="/admin"
                        element={
                          <SurfaceGate id="admin" kicker="ADMIN" title="Roles and audit">
                            <AdminRoute />
                          </SurfaceGate>
                        }
                      />
                      <Route
                        path="*"
                        element={
                          <RouteError
                            kicker="NOT FOUND"
                            title="No screen at this address"
                            error={new ApiError(404, 'not-found', 'That route does not exist.')}
                            onRetry={() => window.history.back()}
                          />
                        }
                      />
                    </Routes>
                  </Suspense>
                </Boundary>
              </main>
            </div>
            <PageTabs role={activeRole} />
          </SessionProvider>
        )}
      </div>
    </ThemeProvider>
  );
}
