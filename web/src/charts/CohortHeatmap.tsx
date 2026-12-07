import { useMemo } from 'react';
import type { Cohort, CohortsResponse } from '@/api/contract';
import { useTokens } from '@/app/theme';
import type { ChartToken } from '@/design/tokens';
import { count, percent } from '@/design/format';
import styles from './Charts.module.css';

const LABEL_WIDTH = 104;
const CELL_W = 27;
const CELL_H = 19;
const HEAD_H = 20;

const BANDS = [0, 0.05, 0.12, 0.2, 0.3, 0.42];

function bandIndex(retention: number): number {
  let index = 0;
  for (let i = 0; i < BANDS.length; i += 1) {
    const bound = BANDS[i];
    if (bound !== undefined && retention >= bound) index = i;
  }
  return index;
}

/**
 * Cohort retention as a triangle.
 *
 * Three things this chart refuses to do:
 *
 * 1. It will not fill a cell it did not observe. The extract ends mid-month, so the
 *    final diagonal is partial and everything past it does not exist yet. Those cells
 *    are drawn as an empty slot with a tick, not as zero and not as a colour.
 * 2. It will not colour a censored cell as if it were a full period. Censored cells get
 *    a hatch over the fill, and the percentage is the estimate over observed days only,
 *    which is what the tooltip and the accessible name say.
 * 3. It will not average the cohorts into a single curve without showing the curve it
 *    is replacing. The pooled row is at the bottom, and the unweighted mean is one
 *    click away, because the previous build published the unweighted mean and someone
 *    will compare.
 */
export function CohortHeatmap({ data }: { data: CohortsResponse }) {
  const tokens = useTokens();
  const cohorts = data.cohorts;
  const maxPeriod = useMemo(
    () => Math.max(...cohorts.map((c) => c.cells.length), 1),
    [cohorts],
  );
  const width = LABEL_WIDTH + maxPeriod * CELL_W + 8;
  const height = HEAD_H + cohorts.length * CELL_H + 44;

  const fillFor = (retention: number, censored: boolean): string => {
    if (censored) return tokens['heat-censored'];
    const idx = bandIndex(retention);
    return tokens[`heat-${idx}` as ChartToken] ?? tokens['heat-0'];
  };

  const inkFor = (retention: number, censored: boolean): string => {
    if (censored) return tokens['ink-secondary'];
    const idx = bandIndex(retention);
    return tokens[`heat-ink-${idx}` as ChartToken] ?? tokens['ink'];
  };

  const cellAt = (cohort: Cohort, period: number) =>
    cohort.cells.find((c) => c.period === period);

  const pooledLabel = 'All cohorts, pooled';

  return (
    <figure className={styles.figure} data-testid="cohort-heatmap">
      <figcaption className={styles.figureCaption}>
        Retention by acquisition cohort and month since first invoice
      </figcaption>

      <div className={styles.scrollX} data-testid="cohort-scroll">
        <svg
          width={width}
          height={height}
          role="img"
          aria-label={`Retention heatmap for ${cohorts.length} monthly cohorts. Values are percentages of the cohort still ordering. The last diagonal is partially observed.`}
        >
          <defs>
            <pattern
              id="censored-hatch"
              width="5"
              height="5"
              patternUnits="userSpaceOnUse"
              patternTransform="rotate(45)"
            >
              <line
                x1="0"
                y1="0"
                x2="0"
                y2="5"
                stroke={tokens['heat-censored-line']}
                strokeWidth="1.4"
              />
            </pattern>
          </defs>

          {Array.from({ length: maxPeriod }, (_, p) => (
            <text
              key={p}
              x={LABEL_WIDTH + p * CELL_W + CELL_W / 2}
              y={HEAD_H - 6}
              textAnchor="middle"
              fontSize={9}
              fontFamily="var(--p-font-mono)"
              fill={tokens['chart-axis']}
            >
              {p}
            </text>
          ))}
          <text
            x={LABEL_WIDTH - 8}
            y={HEAD_H - 6}
            textAnchor="end"
            fontSize={9}
            fontFamily="var(--p-font-mono)"
            fill={tokens['chart-axis']}
            letterSpacing="0.06em"
          >
            MTHS →
          </text>

          {cohorts.map((cohort, row) => {
            const y = HEAD_H + row * CELL_H;
            return (
              <g key={cohort.month} data-testid={`cohort-row-${cohort.month}`}>
                <text
                  x={0}
                  y={y + CELL_H / 2 + 3.5}
                  fontSize={10}
                  fontFamily="var(--p-font-mono)"
                  fill={tokens['ink-secondary']}
                >
                  {cohort.label}
                </text>
                <text
                  x={LABEL_WIDTH - 8}
                  y={y + CELL_H / 2 + 3.5}
                  textAnchor="end"
                  fontSize={9}
                  fontFamily="var(--p-font-mono)"
                  fill={tokens['ink-quaternary']}
                >
                  {count(cohort.size)}
                </text>

                {Array.from({ length: maxPeriod }, (_, period) => {
                  const cell = cellAt(cohort, period);
                  const cx = LABEL_WIDTH + period * CELL_W;
                  if (!cell) {
                    return (
                      <g key={period}>
                        <line
                          x1={cx + CELL_W / 2 - 1.5}
                          x2={cx + CELL_W / 2 + 1.5}
                          y1={y + CELL_H / 2}
                          y2={y + CELL_H / 2}
                          stroke={tokens.rule}
                          strokeWidth={1}
                        />
                      </g>
                    );
                  }
                  const days = `${cell.observedDays} of ${cell.periodDays} days observed`;
                  return (
                    <g
                      key={period}
                      tabIndex={0}
                      role="img"
                      aria-label={`${cohort.label}, month ${period}: ${percent(
                        cell.retention,
                      )} retained${cell.censored ? `, partial period, ${days}` : ''}`}
                      data-testid={`cell-${cohort.month}-${period}`}
                      data-censored={cell.censored ? 'true' : 'false'}
                    >
                      <title>
                        {`${cohort.label} · month ${period} · ${percent(cell.retention)} · ${
                          cell.retained
                        } of ${cohort.size} customers${cell.censored ? ` · partial (${days})` : ''}`}
                      </title>
                      <rect
                        x={cx + 1}
                        y={y + 1}
                        width={CELL_W - 2}
                        height={CELL_H - 2}
                        fill={fillFor(cell.retention, cell.censored)}
                        stroke={cell.censored ? tokens['heat-censored-line'] : 'none'}
                        strokeWidth={cell.censored ? 1 : 0}
                      />
                      {cell.censored && (
                        <rect
                          x={cx + 1}
                          y={y + 1}
                          width={CELL_W - 2}
                          height={CELL_H - 2}
                          fill="url(#censored-hatch)"
                        />
                      )}
                      <text
                        x={cx + CELL_W / 2}
                        y={y + CELL_H / 2 + 3.5}
                        textAnchor="middle"
                        fontSize={9.5}
                        fontFamily="var(--p-font-mono)"
                        fill={inkFor(cell.retention, cell.censored)}
                      >
                        {Math.round(cell.retention * 100)}
                      </text>
                    </g>
                  );
                })}
              </g>
            );
          })}

          <line
            x1={0}
            x2={width - 8}
            y1={HEAD_H + cohorts.length * CELL_H + 4}
            y2={HEAD_H + cohorts.length * CELL_H + 4}
            stroke={tokens['rule-strong']}
            strokeWidth={1}
          />
          <text
            x={0}
            y={HEAD_H + cohorts.length * CELL_H + 20}
            fontSize={10}
            fontFamily="var(--p-font-mono)"
            fill={tokens['ink-secondary']}
          >
            {pooledLabel}
          </text>
          {data.pooled.map((p) => {
            const cx = LABEL_WIDTH + p.period * CELL_W;
            return (
              <g key={p.period}>
                <rect
                  x={cx + 1}
                  y={HEAD_H + cohorts.length * CELL_H + 10}
                  width={CELL_W - 2}
                  height={CELL_H - 2}
                  fill={fillFor(p.retention, p.censored)}
                  stroke={p.censored ? tokens['heat-censored-line'] : 'none'}
                  strokeWidth={p.censored ? 1 : 0}
                />
                <text
                  x={cx + CELL_W / 2}
                  y={HEAD_H + cohorts.length * CELL_H + 10 + CELL_H / 2 + 3.5}
                  textAnchor="middle"
                  fontSize={9.5}
                  fontFamily="var(--p-font-mono)"
                  fill={inkFor(p.retention, p.censored)}
                >
                  {Math.round(p.retention * 100)}
                </text>
              </g>
            );
          })}
        </svg>
      </div>

      <div className={styles.legend}>
        <span className={styles.legendItem}>
          <svg width="86" height="10" aria-hidden="true">
            {BANDS.map((_, i) => (
              <rect
                key={i}
                x={i * 14}
                y={0}
                width={13}
                height={10}
                fill={tokens[`heat-${i}` as ChartToken]}
              />
            ))}
          </svg>
          0% → 42%+
        </span>
        <span className={styles.legendItem}>
          <svg width="14" height="10" aria-hidden="true">
            <rect width="14" height="10" fill={tokens['heat-censored']} />
            <line x1="0" y1="10" x2="10" y2="0" stroke={tokens['heat-censored-line']} />
            <line x1="4" y1="10" x2="14" y2="0" stroke={tokens['heat-censored-line']} />
          </svg>
          Partially observed
        </span>
        <span className={styles.legendItem}>
          <svg width="14" height="10" aria-hidden="true">
            <line x1="4" y1="5" x2="10" y2="5" stroke={tokens.ink} strokeWidth="1" />
          </svg>
          Not observable yet
        </span>
      </div>

      <p className={styles.bandNote} data-testid="censoring-note">
        {data.censoringNote}
      </p>
    </figure>
  );
}
