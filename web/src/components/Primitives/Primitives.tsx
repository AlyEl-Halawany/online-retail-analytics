import type { ReactNode } from 'react';
import styles from './Primitives.module.css';

export function Rule({ strong = false, className }: { strong?: boolean; className?: string }) {
  return (
    <hr
      className={[styles.rule, strong ? styles.ruleStrong : '', className ?? ''].join(' ').trim()}
      aria-hidden="true"
    />
  );
}

/**
 * A section is a label, a hairline and content. It is the only container in the
 * product: no cards, no boxes, no elevation. The hairline does the work a border would
 * do, at a tenth of the visual weight, which is what lets a dense screen stay calm.
 */
export function Section({
  label,
  title,
  meta,
  children,
  id,
  testId,
}: {
  label?: string;
  title?: ReactNode;
  meta?: ReactNode;
  children: ReactNode;
  id?: string;
  testId?: string;
}) {
  return (
    <section className={styles.section} id={id} data-testid={testId} aria-label={label ?? undefined}>
      {(label || title || meta) && (
        <header className={styles.sectionHead}>
          <div className={styles.sectionTitles}>
            {label && <span className="label">{label}</span>}
            {title && <h2 className={styles.sectionTitle}>{title}</h2>}
          </div>
          {meta && <div className={styles.sectionMeta}>{meta}</div>}
        </header>
      )}
      <Rule />
      <div className={styles.sectionBody}>{children}</div>
    </section>
  );
}

export type SignalTone = 'good' | 'warn' | 'bad' | 'info' | 'idle';

const GLYPH: Record<SignalTone, string> = {
  good: '\u2713',
  warn: '!',
  bad: '\u00d7',
  info: 'i',
  idle: '\u00b7',
};

/**
 * A state is never colour alone. Every signal carries a glyph and every signal carries
 * the word. A user with deuteranopia, or on a projector, or in forced-colours mode,
 * reads exactly what a user with full colour vision reads.
 */
export function Signal({
  tone,
  children,
  compact = false,
  testId,
}: {
  tone: SignalTone;
  children: ReactNode;
  compact?: boolean;
  testId?: string;
}) {
  return (
    <span
      className={[styles.signal, styles[`tone_${tone}`] ?? '', compact ? styles.signalCompact : '']
        .join(' ')
        .trim()}
      data-tone={tone}
      data-testid={testId}
    >
      <span className={styles.glyph} aria-hidden="true">
        {GLYPH[tone]}
      </span>
      <span className={styles.signalText}>{children}</span>
    </span>
  );
}

/**
 * A proportion bar with the number beside it. Used where a bar earns its place: the
 * relative weight of two things that share a total. Never used as decoration.
 */
export function Meter({
  value,
  tone = 'idle',
  label,
  testId,
}: {
  value: number;
  tone?: SignalTone;
  label?: string;
  testId?: string;
}) {
  const clamped = Math.max(0, Math.min(1, value));
  return (
    <span className={styles.meter} data-testid={testId} data-tone={tone}>
      <span className={styles.meterTrack} aria-hidden="true">
        <span className={styles.meterFill} style={{ width: `${(clamped * 100).toFixed(2)}%` }} />
      </span>
      {label && <span className={styles.meterLabel}>{label}</span>}
    </span>
  );
}

export function KeyValue({
  items,
  dense = false,
}: {
  items: { label: string; value: ReactNode; hint?: string }[];
  dense?: boolean;
}) {
  return (
    <dl className={[styles.keyValue, dense ? styles.keyValueDense : ''].join(' ').trim()}>
      {items.map((item) => (
        <div className={styles.keyValueRow} key={item.label}>
          <dt className="label">{item.label}</dt>
          <dd className={styles.keyValueValue}>
            {item.value}
            {item.hint && <span className={styles.keyValueHint}>{item.hint}</span>}
          </dd>
        </div>
      ))}
    </dl>
  );
}

/**
 * A statement that qualifies the numbers next to it. This is the component the whole
 * product leans on for honesty: it renders on the same screen as the number it
 * qualifies, at the same weight, and it cannot be collapsed away by default.
 */
export function Note({
  title,
  tone = 'idle',
  children,
  testId,
}: {
  title: string;
  tone?: SignalTone;
  children: ReactNode;
  testId?: string;
}) {
  return (
    <div className={styles.note} data-tone={tone} data-testid={testId}>
      <div className={styles.noteHead}>
        <Signal tone={tone} compact>
          {title}
        </Signal>
      </div>
      <div className={styles.noteBody}>{children}</div>
    </div>
  );
}

export function Tag({ children, tone = 'idle' }: { children: ReactNode; tone?: SignalTone }) {
  return (
    <span className={styles.tag} data-tone={tone}>
      {children}
    </span>
  );
}

export function Flag({ children, title }: { children: ReactNode; title?: string }) {
  return (
    <span className={styles.flag} title={title}>
      <span aria-hidden="true">{'\u25b8'}</span>
      {children}
    </span>
  );
}
