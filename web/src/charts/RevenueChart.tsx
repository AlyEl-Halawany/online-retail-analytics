import { useMemo, useState } from 'react';
import { scaleLinear, scalePoint } from 'd3-scale';
import { area, line } from 'd3-shape';
import type { RevenueResponse } from '@/api/contract';
import { useTokens } from '@/app/theme';
import { money, moneyCompact } from '@/design/format';
import { useMeasure } from './useMeasure';
import styles from './Charts.module.css';

/**
 * Revenue over time, with an uncertainty band.
 *
 * The band is only drawn where it exists. It is absent on the actual series, because
 * realised revenue has no interval, and present on the three projected months, because
 * those are estimates. Drawing a band across the whole series would imply the history
 * was uncertain too; drawing none would imply the forecast was a fact.
 *
 * The retired model is available as a toggle rather than hidden. Its interval is the
 * reason it was retired, and a reader deserves to see the thing that was replaced.
 */
export function RevenueChart({ data }: { data: RevenueResponse }) {
  const tokens = useTokens();
  const [ref, width] = useMeasure<HTMLDivElement>();
  const [showRetired, setShowRetired] = useState(false);
  const [hover, setHover] = useState<number | null>(null);

  const height = 300;
  const margin = { top: 18, right: 76, bottom: 28, left: 8 };
  const innerWidth = Math.max(240, width - margin.left - margin.right);
  const innerHeight = height - margin.top - margin.bottom;

  const points = data.points;
  const allValues = points.flatMap((p) => [p.actual ?? 0, p.lower ?? 0, p.upper ?? 0]);
  const max = Math.max(...allValues, 1) * 1.06;

  const x = useMemo(
    () =>
      scalePoint<string>()
        .domain(points.map((p) => p.month))
        .range([0, innerWidth])
        .padding(0.35),
    [points, innerWidth],
  );
  const y = useMemo(() => scaleLinear().domain([0, max]).range([innerHeight, 0]).nice(), [max, innerHeight]);

  const actualPoints = points.filter((p) => p.actual !== null);
  const scenarioPoints = points.filter((p) => p.estimate !== null);
  // The final month is only partly observed, so it is drawn apart from the solid series
  // and the projection is bridged from the last complete month rather than from a number
  // that covers a fraction of its days.
  const completePoints = actualPoints.filter((p) => !p.partial);
  const partialPoint = actualPoints.find((p) => p.partial) ?? null;
  const hasScenario = data.points.some((p) => p.estimate !== null);
  const hasBand = data.bandSource !== null;
  const hasRetired = data.retired !== null;
  const lastActual = completePoints[completePoints.length - 1];

  const actualPath = line<{ month: string; value: number }>()
    .x((d) => x(d.month) ?? 0)
    .y((d) => y(d.value))(
    completePoints.map((p) => ({ month: p.month, value: p.actual ?? 0 })),
  );

  const partialPath =
    lastActual && partialPoint
      ? line<{ month: string; value: number }>()
          .x((d) => x(d.month) ?? 0)
          .y((d) => y(d.value))([
          { month: lastActual.month, value: lastActual.actual ?? 0 },
          { month: partialPoint.month, value: partialPoint.actual ?? 0 },
        ])
      : null;

  const bridge = lastActual
    ? [{ month: lastActual.month, value: lastActual.actual ?? 0 }].concat(
        scenarioPoints.map((p) => ({ month: p.month, value: p.estimate ?? 0 })),
      )
    : [];

  const scenarioPath = line<{ month: string; value: number }>()
    .x((d) => x(d.month) ?? 0)
    .y((d) => y(d.value))(bridge);

  const bandPath = area<{ month: string; lower: number; upper: number }>()
    .x((d) => x(d.month) ?? 0)
    .y0((d) => y(d.lower))
    .y1((d) => y(d.upper))(
    scenarioPoints.map((p) => ({
      month: p.month,
      lower: p.lower ?? 0,
      upper: p.upper ?? 0,
    })),
  );

  const ticks = y.ticks(5);
  const hovered = hover !== null ? points[hover] : null;

  return (
    <figure className={styles.figure} data-testid="revenue-chart">
      <div className={styles.figureHead}>
        <figcaption className={styles.figureCaption}>
          {hasScenario
            ? 'Revenue by month, realised and three months of projection'
            : 'Revenue by month, realised only'}
        </figcaption>
        {hasRetired && (
          <button
            type="button"
            className={styles.toggle}
            onClick={() => setShowRetired((v) => !v)}
            aria-pressed={showRetired}
            data-testid="toggle-retired-forecast"
          >
            <span aria-hidden="true">{showRetired ? '\u2713' : '\u25a1'}</span>
            Retired SARIMAX
          </button>
        )}
      </div>

      <div ref={ref} className={styles.canvas}>
        <svg
          width={width}
          height={height}
          role="img"
          aria-label="Revenue by month from the start of the window to three months of projection. A table of the same values follows."
        >
          <g transform={`translate(${margin.left},${margin.top})`}>
            {ticks.map((tick) => (
              <g key={tick}>
                <line
                  x1={0}
                  x2={innerWidth}
                  y1={y(tick)}
                  y2={y(tick)}
                  stroke={tokens['chart-grid']}
                  strokeWidth={1}
                />
                <text
                  x={innerWidth + 8}
                  y={y(tick)}
                  dy="0.32em"
                  fill={tokens['chart-axis']}
                  fontSize={10}
                  fontFamily="var(--p-font-mono)"
                >
                  {moneyCompact(tick)}
                </text>
              </g>
            ))}

            {bandPath && (
              <path
                d={bandPath}
                fill={tokens['chart-band']}
                stroke={tokens['chart-band-edge']}
                strokeWidth={1}
                strokeDasharray="2 3"
                data-testid="revenue-band"
              />
            )}

            {showRetired &&
              data.retired?.points.map((p) => {
                const cx = x(p.month);
                if (cx === undefined) return null;
                return (
                  <g key={p.month}>
                    <line
                      x1={cx}
                      x2={cx}
                      y1={y(Math.max(0, p.upper))}
                      y2={y(Math.max(0, p.lower))}
                      stroke={tokens.bad}
                      strokeWidth={1}
                      strokeDasharray="1 3"
                      opacity={0.85}
                    />
                    <circle cx={cx} cy={y(p.estimate)} r={2} fill="none" stroke={tokens.bad} strokeWidth={1.4} />
                  </g>
                );
              })}

            {actualPath && (
              <path d={actualPath} fill="none" stroke={tokens['series-1']} strokeWidth={1.6} />
            )}
            {scenarioPath && (
              <path
                d={scenarioPath}
                fill="none"
                stroke={tokens['series-1']}
                strokeWidth={1.6}
                strokeDasharray="4 3"
              />
            )}

            {partialPath && (
              <path
                d={partialPath}
                fill="none"
                stroke={tokens['series-1']}
                strokeWidth={1.4}
                strokeDasharray="2 2"
              />
            )}

            {completePoints.map((p) => {
              const cx = x(p.month);
              if (cx === undefined) return null;
              return (
                <circle
                  key={p.month}
                  cx={cx}
                  cy={y(p.actual ?? 0)}
                  r={2.2}
                  fill={tokens['series-1']}
                />
              );
            })}

            {partialPoint &&
              (() => {
                const cx = x(partialPoint.month);
                if (cx === undefined) return null;
                return (
                  <g data-testid="partial-month-marker">
                    <circle
                      cx={cx}
                      cy={y(partialPoint.actual ?? 0)}
                      r={3}
                      fill={tokens.ground}
                      stroke={tokens['series-1']}
                      strokeWidth={1.4}
                    />
                    <text
                      x={cx}
                      y={y(partialPoint.actual ?? 0) - 9}
                      textAnchor="middle"
                      fontSize={8.5}
                      fontFamily="var(--p-font-mono)"
                      fill={tokens['chart-axis']}
                    >
                      partial
                    </text>
                  </g>
                );
              })()}

            {scenarioPoints.map((p) => {
              const cx = x(p.month);
              if (cx === undefined) return null;
              return (
                <circle
                  key={p.month}
                  cx={cx}
                  cy={y(p.estimate ?? 0)}
                  r={2.6}
                  fill={tokens.ground}
                  stroke={tokens['series-1']}
                  strokeWidth={1.4}
                />
              );
            })}

            <line
              x1={0}
              x2={innerWidth}
              y1={y(0)}
              y2={y(0)}
              stroke={tokens['chart-axis']}
              strokeWidth={1}
            />

            {points.map((p, i) => {
              const cx = x(p.month) ?? 0;
              const step = innerWidth / Math.max(1, points.length);
              return (
                <rect
                  key={p.month}
                  x={cx - step / 2}
                  y={0}
                  width={step}
                  height={innerHeight}
                  fill="transparent"
                  onMouseEnter={() => setHover(i)}
                  onMouseLeave={() => setHover(null)}
                  onFocus={() => setHover(i)}
                  onBlur={() => setHover(null)}
                  tabIndex={-1}
                />
              );
            })}

            {hovered && (
              <line
                x1={x(hovered.month) ?? 0}
                x2={x(hovered.month) ?? 0}
                y1={0}
                y2={innerHeight}
                stroke={tokens['chart-ref']}
                strokeWidth={1}
                strokeDasharray="2 2"
              />
            )}

            {points.map((p, i) => {
              if (i % 3 !== 0 && i !== points.length - 1) return null;
              const cx = x(p.month) ?? 0;
              return (
                <text
                  key={p.month}
                  x={cx}
                  y={innerHeight + 16}
                  textAnchor="middle"
                  fill={tokens['chart-axis']}
                  fontSize={10}
                  fontFamily="var(--p-font-mono)"
                >
                  {p.label.replace(' 20', " '")}
                </text>
              );
            })}
          </g>
        </svg>
      </div>

      {hovered && (
        <div className={styles.readout} data-testid="revenue-readout" role="status">
          <span className={styles.readoutKey}>{hovered.label}</span>
          {hovered.actual !== null && <span>realised {money(hovered.actual)}</span>}
          {hovered.estimate !== null && (
            <span>
              projection {money(hovered.estimate)} · 80% band {money(hovered.lower ?? 0)} to{' '}
              {money(hovered.upper ?? 0)}
            </span>
          )}
        </div>
      )}

      <div className={styles.legend}>
        <span className={styles.legendItem}>
          <svg width="22" height="8" aria-hidden="true">
            <line x1="0" x2="22" y1="4" y2="4" stroke={tokens['series-1']} strokeWidth="1.6" />
          </svg>
          Realised
        </span>
        {hasScenario && (
          <span className={styles.legendItem}>
            <svg width="22" height="8" aria-hidden="true">
              <line
                x1="0"
                x2="22"
                y1="4"
                y2="4"
                stroke={tokens['series-1']}
                strokeWidth="1.6"
                strokeDasharray="4 3"
              />
            </svg>
            Projection
          </span>
        )}
        {hasBand && (
          <span className={styles.legendItem}>
            <svg width="22" height="10" aria-hidden="true">
              <rect x="0" y="1" width="22" height="8" fill={tokens['chart-band']} stroke={tokens['chart-band-edge']} strokeDasharray="2 3" />
            </svg>
            {data.bandLabel ?? '80% empirical band'}
          </span>
        )}
        {showRetired && hasRetired && (
          <span className={styles.legendItem}>
            <svg width="22" height="10" aria-hidden="true">
              <line x1="11" x2="11" y1="0" y2="10" stroke={tokens.bad} strokeDasharray="1 3" />
            </svg>
            Retired SARIMAX, 95% interval
          </span>
        )}
      </div>

      {partialPoint && (
        <p className={styles.bandNote} data-testid="partial-note">
          The final month is observed for part of its days. Its point is hollow and the line into
          it is dashed, because a partial month is not comparable to a full one.
        </p>
      )}

      <p className={styles.bandNote} data-testid="band-source">
        {data.bandSource === null
          ? 'This service publishes no interval on the series, so the chart draws no band.'
          : data.bandSource}{' '}
        {data.backtest
          ? `Backtest MAPE ${data.backtest.mape.toFixed(1)}% over ${data.backtest.months} months using a ${data.backtest.method}.`
          : ''}
      </p>

      <details className={styles.dataDetails}>
        <summary>Values behind this chart</summary>
        <table className={styles.dataTable}>
          <caption className="sr-only">Revenue by month, realised</caption>
          <thead>
            <tr>
              <th scope="col">Month</th>
              <th scope="col">Realised</th>
              {hasScenario && <th scope="col">Scenario</th>}
              {hasScenario && <th scope="col">Low</th>}
              {hasScenario && <th scope="col">High</th>}
            </tr>
          </thead>
          <tbody>
            {points.map((p) => (
              <tr key={p.month}>
                <th scope="row">{p.label}</th>
                <td>{p.actual === null ? '—' : money(p.actual)}</td>
                {hasScenario && <td>{p.estimate === null ? '—' : money(p.estimate)}</td>}
                {hasScenario && <td>{p.lower === null ? '—' : money(p.lower)}</td>}
                {hasScenario && <td>{p.upper === null ? '—' : money(p.upper)}</td>}
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </figure>
  );
}
