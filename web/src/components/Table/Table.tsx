import {
  useCallback,
  useEffect,
  useId,
  useRef,
  useState,
  type KeyboardEvent,
  type ReactNode,
} from 'react';
import styles from './Table.module.css';

export interface Column<T> {
  key: string;
  label: string;
  /** Right-aligned, tabular, mono. Every number in this product is one of these. */
  numeric?: boolean;
  /** Long prose belongs in a column that wraps. Numbers and identifiers never do. */
  wrap?: boolean;
  width?: string;
  sortKey?: string;
  render: (row: T, index: number) => ReactNode;
  /** Spoken in place of the visible label for screen readers. */
  srLabel?: string;
}

export interface TableProps<T> {
  columns: Column<T>[];
  rows: T[];
  getRowId: (row: T) => string;
  caption: string;
  /** Visually hidden; the caption is the visible label. */
  ariaLabel?: string;
  dense?: boolean;
  onActivate?: (row: T) => void;
  sort?: { key: string; direction: 'asc' | 'desc' } | null;
  onSortChange?: (key: string) => void;
  emptyMessage?: string;
  testId?: string;
  rowTestId?: (row: T) => string;
}

/**
 * A grid, not a table.
 *
 * A screen-reader user gets `role="grid"`, a caption, a row count and column headers
 * bound to cells. A keyboard user gets one tab stop, arrow keys to move between rows,
 * Home and End, Page Up and Page Down, and Enter to open the focused row. That is the
 * difference between a table a mouse user can read and a table everyone can read, and
 * it is why the customer list is not a div soup with click handlers.
 */
export function Table<T>({
  columns,
  rows,
  getRowId,
  caption,
  ariaLabel,
  dense = false,
  onActivate,
  sort,
  onSortChange,
  emptyMessage = 'No rows match the current filters.',
  testId,
  rowTestId,
}: TableProps<T>) {
  const [active, setActive] = useState(0);
  const bodyRef = useRef<HTMLTableSectionElement>(null);
  const gridId = useId();

  useEffect(() => {
    if (active > rows.length - 1) setActive(Math.max(0, rows.length - 1));
  }, [rows.length, active]);

  const focusRow = useCallback((index: number) => {
    const body = bodyRef.current;
    if (!body) return;
    const next = body.querySelectorAll<HTMLTableRowElement>('tr[data-row]')[index];
    if (next) {
      setActive(index);
      next.focus();
    }
  }, []);

  const onKeyDown = useCallback(
    (event: KeyboardEvent<HTMLTableSectionElement>) => {
      const last = rows.length - 1;
      switch (event.key) {
        case 'ArrowDown':
          event.preventDefault();
          focusRow(Math.min(last, active + 1));
          break;
        case 'ArrowUp':
          event.preventDefault();
          focusRow(Math.max(0, active - 1));
          break;
        case 'Home':
          event.preventDefault();
          focusRow(0);
          break;
        case 'End':
          event.preventDefault();
          focusRow(last);
          break;
        case 'PageDown':
          event.preventDefault();
          focusRow(Math.min(last, active + 10));
          break;
        case 'PageUp':
          event.preventDefault();
          focusRow(Math.max(0, active - 10));
          break;
        case 'Enter':
        case ' ': {
          const row = rows[active];
          if (row && onActivate) {
            event.preventDefault();
            onActivate(row);
          }
          break;
        }
        default:
          break;
      }
    },
    [active, focusRow, onActivate, rows],
  );

  return (
    <div className={styles.wrap} data-dense={dense ? 'true' : 'false'}>
      <table
        className={styles.table}
        role="grid"
        aria-label={ariaLabel ?? caption}
        aria-rowcount={rows.length + 1}
        aria-colcount={columns.length}
        data-testid={testId}
        data-grid-id={gridId}
      >
        <caption className="sr-only">{caption}</caption>
        <thead>
          <tr role="row" aria-rowindex={1}>
            {columns.map((column) => {
              const isSorted = sort?.key === column.sortKey && Boolean(column.sortKey);
              return (
                <th
                  key={column.key}
                  scope="col"
                  role="columnheader"
                  aria-sort={isSorted ? (sort?.direction === 'asc' ? 'ascending' : 'descending') : 'none'}
                  className={[styles.th, column.numeric ? styles.numeric : ''].join(' ').trim()}
                  style={column.width ? { width: column.width } : undefined}
                >
                  {column.sortKey && onSortChange ? (
                    <button
                      type="button"
                      className={styles.sortButton}
                      onClick={() => onSortChange(column.sortKey as string)}
                      data-testid={`sort-${column.sortKey}`}
                    >
                      <span className="label">{column.label}</span>
                      <span className={styles.sortMark} aria-hidden="true">
                        {isSorted ? (sort?.direction === 'asc' ? '\u2191' : '\u2193') : ''}
                      </span>
                      <span className="sr-only">
                        {isSorted
                          ? `, sorted ${sort?.direction === 'asc' ? 'ascending' : 'descending'}`
                          : ', sortable'}
                      </span>
                    </button>
                  ) : (
                    <span className="label">{column.label}</span>
                  )}
                  {column.srLabel && <span className="sr-only">{column.srLabel}</span>}
                </th>
              );
            })}
          </tr>
        </thead>
        <tbody ref={bodyRef} onKeyDown={onKeyDown}>
          {rows.length === 0 && (
            <tr className={styles.emptyRow}>
              <td className={styles.emptyCell} colSpan={columns.length}>
                {emptyMessage}
              </td>
            </tr>
          )}
          {rows.map((row, index) => (
            <tr
              key={getRowId(row)}
              data-row=""
              role="row"
              aria-rowindex={index + 2}
              tabIndex={index === active ? 0 : -1}
              className={styles.row}
              onFocus={() => setActive(index)}
              onDoubleClick={onActivate ? () => onActivate(row) : undefined}
              data-testid={rowTestId ? rowTestId(row) : undefined}
              data-active={index === active ? 'true' : 'false'}
            >
              {columns.map((column, columnIndex) => {
                const content = column.render(row, index);
                return columnIndex === 0 ? (
                  <th
                    key={column.key}
                    scope="row"
                    role="rowheader"
                    className={[styles.td, styles.rowHeader, column.numeric ? styles.numeric : '']
                      .join(' ')
                      .trim()}
                  >
                    {onActivate ? (
                      <button
                        type="button"
                        className={styles.rowButton}
                        onClick={() => onActivate(row)}
                        tabIndex={-1}
                      >
                        {content}
                      </button>
                    ) : (
                      content
                    )}
                  </th>
                ) : (
                  <td
                    key={column.key}
                    role="gridcell"
                    className={[styles.td, column.numeric ? styles.numeric : '', column.wrap ? styles.wrapCell : '']
                      .join(' ')
                      .trim()}
                  >
                    {content}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
