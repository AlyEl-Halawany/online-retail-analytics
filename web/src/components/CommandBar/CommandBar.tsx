import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { api } from '@/api/client';
import type { DataScope, Role, ScoreBasis, SearchHit } from '@/api/contract';
import { useTheme } from '@/app/theme';
import { ROLE_LABEL } from '@/app/session';
import { dateOrUnknown } from '@/design/format';
import styles from './CommandBar.module.css';

const ROLES: Role[] = ['analyst', 'marketing', 'executive', 'admin'];

export function CommandBar({
  role,
  onRoleChange,
  scope,
  basis,
  user,
}: {
  role: Role;
  onRoleChange: (role: Role) => void;
  scope: DataScope;
  basis: ScoreBasis;
  user: string;
}) {
  const [paletteOpen, setPaletteOpen] = useState(false);
  const { theme, toggle } = useTheme();
  const navigate = useNavigate();

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const isPaletteKey = (event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k';
      if (isPaletteKey) {
        event.preventDefault();
        setPaletteOpen((open) => !open);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  const openHit = useCallback(
    (hit: SearchHit) => {
      setPaletteOpen(false);
      navigate(hit.href);
    },
    [navigate],
  );

  return (
    <>
      <header className={styles.bar} data-testid="command-bar">
        <div className={styles.identity}>
          <span className={styles.wordmark} data-testid="wordmark">
            Ledger
          </span>
          <span className={styles.scope} data-testid="scope-window">
            <span className={styles.scopeKey}>facts</span>
            {dateOrUnknown(scope.windowStart)} {'\u2192'} {dateOrUnknown(scope.windowEnd)}
          </span>
          <span className={styles.scope} data-testid="scope-basis">
            <span className={styles.scopeKey}>as of</span>
            {dateOrUnknown(basis.asOf)}
            <span className={styles.sep} aria-hidden="true">
              /
            </span>
            {basis.modelVersion}
            <span className={styles.sep} aria-hidden="true">
              /
            </span>
            {basis.featureSetVersion}
          </span>
        </div>

        <button
          type="button"
          className={styles.palette}
          onClick={() => setPaletteOpen(true)}
          aria-haspopup="dialog"
          data-testid="open-palette"
        >
          <span className={styles.paletteHint}>Search or jump to</span>
          <kbd className={styles.kbd}>{'\u2318'}K</kbd>
        </button>

        <div className={styles.controls}>
          <button
            type="button"
            className={styles.control}
            onClick={toggle}
            data-testid="toggle-theme"
            aria-pressed={theme === 'light'}
          >
            <span className="label">Theme</span>
            <span className={styles.controlValue}>{theme === 'light' ? 'Light' : 'Dark'}</span>
          </button>

          <label className={styles.control}>
            <span className="label">Role</span>
            <select
              className={styles.select}
              value={role}
              onChange={(event) => onRoleChange(event.target.value as Role)}
              data-testid="role-switch"
              aria-label="Viewing as role"
            >
              {ROLES.map((option) => (
                <option key={option} value={option}>
                  {ROLE_LABEL[option]}
                </option>
              ))}
            </select>
          </label>

          <span className={styles.user} data-testid="signed-in-user">
            <span className={styles.userDot} aria-hidden="true" />
            {user}
          </span>
        </div>
      </header>

      {paletteOpen && <Palette onClose={() => setPaletteOpen(false)} onOpen={openHit} />}
    </>
  );
}

function Palette({ onClose, onOpen }: { onClose: () => void; onOpen: (hit: SearchHit) => void }) {
  const [query, setQuery] = useState('');
  const [hits, setHits] = useState<SearchHit[]>([]);
  const [active, setActive] = useState(0);
  const [loading, setLoading] = useState(true);
  const inputRef = useRef<HTMLInputElement>(null);
  const dialogRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    inputRef.current?.focus();
  }, []);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    const handle = setTimeout(() => {
      api
        .search(query)
        .then((results) => {
          if (cancelled) return;
          setHits(results);
          setActive(0);
        })
        .finally(() => {
          if (!cancelled) setLoading(false);
        });
    }, 60);
    return () => {
      cancelled = true;
      clearTimeout(handle);
    };
  }, [query]);

  const onKeyDown = useCallback(
    (event: React.KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        onClose();
        return;
      }
      if (event.key === 'ArrowDown') {
        event.preventDefault();
        setActive((i) => Math.min(hits.length - 1, i + 1));
        return;
      }
      if (event.key === 'ArrowUp') {
        event.preventDefault();
        setActive((i) => Math.max(0, i - 1));
        return;
      }
      if (event.key === 'Enter') {
        const hit = hits[active];
        if (hit) {
          event.preventDefault();
          onOpen(hit);
        }
        return;
      }
      if (event.key === 'Tab') {
        // A modal that leaks focus is a modal a keyboard user gets stuck in.
        const focusable = dialogRef.current?.querySelectorAll<HTMLElement>(
          'input, button, [href], [tabindex]:not([tabindex="-1"])',
        );
        if (!focusable || focusable.length === 0) return;
        const first = focusable[0];
        const last = focusable[focusable.length - 1];
        if (!event.shiftKey && document.activeElement === last && first) {
          event.preventDefault();
          first.focus();
        } else if (event.shiftKey && document.activeElement === first && last) {
          event.preventDefault();
          last.focus();
        }
      }
    },
    [active, hits, onClose, onOpen],
  );

  const grouped = useMemo(() => {
    const screens = hits.filter((h) => h.kind === 'screen');
    const rest = hits.filter((h) => h.kind !== 'screen');
    return { screens, rest };
  }, [hits]);

  return (
    <div className={styles.overlay} onMouseDown={onClose} data-testid="palette-overlay">
      <div
        className={styles.palettePanel}
        role="dialog"
        aria-modal="true"
        aria-label="Search or jump to"
        ref={dialogRef}
        onMouseDown={(event) => event.stopPropagation()}
        onKeyDown={onKeyDown}
        data-testid="palette"
      >
        <div className={styles.paletteInputRow}>
          <span className="label" aria-hidden="true">
            Search
          </span>
          <input
            ref={inputRef}
            className={styles.paletteInput}
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="A customer, a segment, a screen"
            aria-label="Search or jump to"
            aria-controls="palette-results"
            aria-activedescendant={hits[active] ? `palette-hit-${active}` : undefined}
            data-testid="palette-input"
          />
          <kbd className={styles.kbd}>Esc</kbd>
        </div>
        <div className={styles.paletteBody} id="palette-results" role="listbox" aria-label="Results">
          {loading && hits.length === 0 && <p className={styles.paletteEmpty}>Searching…</p>}
          {!loading && hits.length === 0 && (
            <p className={styles.paletteEmpty}>Nothing matches “{query}”.</p>
          )}
          {grouped.screens.length > 0 && (
            <div className={styles.paletteGroup}>
              <span className="label">Screens</span>
              {grouped.screens.map((hit) => (
                <PaletteRow
                  key={hit.id}
                  hit={hit}
                  active={hits.indexOf(hit) === active}
                  index={hits.indexOf(hit)}
                  onOpen={onOpen}
                />
              ))}
            </div>
          )}
          {grouped.rest.length > 0 && (
            <div className={styles.paletteGroup}>
              <span className="label">Customers</span>
              {grouped.rest.map((hit) => (
                <PaletteRow
                  key={hit.id}
                  hit={hit}
                  active={hits.indexOf(hit) === active}
                  index={hits.indexOf(hit)}
                  onOpen={onOpen}
                />
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

function PaletteRow({
  hit,
  active,
  index,
  onOpen,
}: {
  hit: SearchHit;
  active: boolean;
  index: number;
  onOpen: (hit: SearchHit) => void;
}) {
  return (
    <button
      type="button"
      id={`palette-hit-${index}`}
      role="option"
      aria-selected={active}
      className={styles.paletteRow}
      data-active={active ? 'true' : 'false'}
      onClick={() => onOpen(hit)}
      data-testid={`palette-hit-${hit.id}`}
    >
      <span className={styles.paletteRowTitle}>{hit.title}</span>
      <span className={styles.paletteRowSub}>{hit.subtitle}</span>
    </button>
  );
}
