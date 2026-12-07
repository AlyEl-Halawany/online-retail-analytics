import { useTokens } from '@/app/theme';
import styles from './Charts.module.css';

/**
 * A sparkline is only ever decoration on top of a number that is already on screen.
 * It is aria-hidden on purpose: a shape with no axis cannot be read, so it must not be
 * the only place a value exists.
 */
export function Sparkline({
  values,
  width = 96,
  height = 22,
  tone = 'series-1',
}: {
  values: number[];
  width?: number;
  height?: number;
  tone?: 'series-1' | 'series-2' | 'bad' | 'good' | 'ink-tertiary';
}) {
  const tokens = useTokens();
  if (values.length < 2) return <span className={styles.sparkEmpty}>—</span>;

  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = max - min || 1;
  const step = width / (values.length - 1);
  const y = (v: number) => height - 2 - ((v - min) / span) * (height - 4);

  const d = values.map((v, i) => `${i === 0 ? 'M' : 'L'}${i * step},${y(v)}`).join(' ');
  const lastX = (values.length - 1) * step;
  const lastY = y(values[values.length - 1] ?? min);

  return (
    <svg width={width} height={height} aria-hidden="true" className={styles.spark}>
      <path d={d} fill="none" stroke={tokens[tone]} strokeWidth={1.3} />
      <circle cx={lastX} cy={lastY} r={1.8} fill={tokens[tone]} />
    </svg>
  );
}
