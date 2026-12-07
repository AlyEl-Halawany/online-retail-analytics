import type { Segment } from '@/api/contract';
import { count, money, percent } from '@/design/format';
import styles from './Charts.module.css';

/**
 * Segment distribution.
 *
 * A pie chart of these ten segments is a lie: the largest segment holds most of the
 * customers and every other slice becomes a hairline, which reads as "small" when it
 * means "thin". A log axis is a second lie: it makes a 20-customer segment look the
 * same width as a 3,000-customer one. So the scale here is linear and zero-based, the
 * count is printed next to every bar, and a segment whose sample is too small to
 * support its own averages is flagged as such rather than drawn small and left to be
 * misread.
 *
 * Two measures share the row because the interesting fact is the gap between them:
 * where customers sit and where money sits are not the same distribution.
 */
export function SegmentDistribution({
  segments,
  totalCustomers,
  totalRevenue,
}: {
  segments: Segment[];
  totalCustomers: number;
  totalRevenue: number;
}) {
  const ordered = [...segments].sort((a, b) => b.revenue - a.revenue);
  const maxShare = Math.max(...ordered.map((s) => Math.max(s.customerShare, s.revenueShare)), 0.01);

  return (
    <figure className={styles.figure} data-testid="segment-distribution">
      <div className={styles.figureHead}>
        <figcaption className={styles.figureCaption}>
          Where customers sit, and where the money sits
        </figcaption>
        <div className={styles.legend}>
          <span className={styles.legendItem}>
            <span className={styles.swatch} data-kind="customers" /> Share of customers
          </span>
          <span className={styles.legendItem}>
            <span className={styles.swatch} data-kind="revenue" /> Share of revenue
          </span>
        </div>
      </div>

      <div className={styles.axisRow} aria-hidden="true">
        <span className={styles.axisLabel} />
        <span className={styles.axisTrack}>
          {[0, 0.25, 0.5, 0.75, 1].map((t) => (
            <span key={t} className={styles.axisTick} style={{ left: `${(t / maxShare) * 100}%` }}>
              {Math.round(t * 100)}%
            </span>
          ))}
        </span>
        <span className={styles.axisValueLabel}>customers / revenue</span>
      </div>

      <ol className={styles.segmentRows}>
        {ordered.map((segment) => {
          // A null confidence means the service did not label the sample size, which is not
          // the same as a small sample and must not be drawn as one.
          const small = segment.confidence === 'small-sample';
          return (
            <li
              key={segment.id}
              className={styles.segmentRow}
              data-testid={`segment-bar-${segment.id}`}
              data-flag={segment.confidence ?? undefined}
            >
              <span className={styles.segmentName}>
                <span className={styles.segmentLabel}>{segment.name}</span>
                {(segment.ruleIndex !== null || small || segment.confidence === 'catch-all') && (
                  <span className={styles.segmentRule}>
                    {segment.ruleIndex !== null && `rule ${segment.ruleIndex}`}
                    {small && (
                      <span className={styles.flag} title="Too few customers to trust the averages">
                        {' '}
                        · small n
                      </span>
                    )}
                    {segment.confidence === 'catch-all' && (
                      <span className={styles.flag}> · catch-all</span>
                    )}
                  </span>
                )}
              </span>

              <span className={styles.barStack}>
                <span className={styles.barTrack}>
                  <span
                    className={styles.barFill}
                    data-kind="customers"
                    style={{ width: `${(segment.customerShare / maxShare) * 100}%` }}
                  />
                </span>
                <span className={styles.barTrack}>
                  <span
                    className={styles.barFill}
                    data-kind="revenue"
                    style={{ width: `${(segment.revenueShare / maxShare) * 100}%` }}
                  />
                </span>
              </span>

              <span className={styles.segmentValues}>
                <span className={styles.segmentCount}>{count(segment.customers)}</span>
                <span className={styles.segmentRevenue}>{money(segment.revenue)}</span>
                <span className={styles.segmentShare}>{percent(segment.revenueShare)}</span>
              </span>
            </li>
          );
        })}
      </ol>

      <p className={styles.bandNote} data-testid="segment-total">
        {count(totalCustomers)} customers, {money(totalRevenue)} revenue. Linear scale, zero
        based. Shares are of the whole book, so the two bars per row are directly comparable
        across rows.
      </p>
    </figure>
  );
}
