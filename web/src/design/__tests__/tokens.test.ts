import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { contrastRatio, flatten, parseColor, type Rgb } from '../contrast';

/**
 * The token layers are checked, not asserted in a document.
 *
 * Two things are enforced here:
 *   1. Both theme blocks declare exactly the same names. A token that exists only in
 *      dark is a component that renders an invisible colour in light.
 *   2. Every ink-on-ground pair the product actually uses clears WCAG AA in both
 *      themes, after resolving primitives and flattening translucency.
 */

const css = (path: string) => readFileSync(new URL(path, import.meta.url), 'utf8');

const primitiveSource = css('../../styles/tokens/primitive.css');
const semanticSource = css('../../styles/tokens/semantic.css');

function declarations(source: string): Map<string, string> {
  const out = new Map<string, string>();
  const re = /(--[a-z0-9-]+)\s*:\s*([^;]+);/g;
  let match: RegExpExecArray | null;
  while ((match = re.exec(source)) !== null) {
    const name = match[1];
    const value = match[2];
    if (name && value) out.set(name, value.trim());
  }
  return out;
}

function block(theme: 'light' | 'dark'): Map<string, string> {
  const start = semanticSource.indexOf(`[data-theme='${theme}']`);
  expect(start, `missing ${theme} block`).toBeGreaterThan(-1);
  const open = semanticSource.indexOf('{', start);
  const close = semanticSource.indexOf('\n}', open);
  return declarations(semanticSource.slice(open, close));
}

const primitives = declarations(primitiveSource);

function resolve(name: string, scope: Map<string, string>, depth = 0): string {
  if (depth > 6) throw new Error(`cyclic token ${name}`);
  const raw = scope.get(name) ?? primitives.get(name);
  if (!raw) throw new Error(`unresolved token ${name}`);
  const reference = raw.match(/^var\((--[a-z0-9-]+)\)$/);
  if (reference && reference[1]) return resolve(reference[1], scope, depth + 1);
  return raw;
}

function colour(name: string, scope: Map<string, string>): Rgb {
  const value = resolve(name, scope);
  const parsed = parseColor(value);
  if (!parsed) throw new Error(`${name} is not a parseable colour: ${value}`);
  return parsed;
}

const themes = { light: block('light'), dark: block('dark') } as const;

describe('token layers', () => {
  it('declares the same semantic names in both themes', () => {
    const light = [...themes.light.keys()].sort();
    const dark = [...themes.dark.keys()].sort();
    expect(light).toEqual(dark);
    expect(light.length).toBeGreaterThan(50);
  });

  it('declares every semantic token exactly once per theme', () => {
    for (const [theme, scope] of Object.entries(themes)) {
      const names = [...scope.keys()];
      expect(new Set(names).size, `${theme} has duplicate declarations`).toBe(names.length);
    }
  });

  it('resolves every semantic token to a colour or a dimension, in both themes', () => {
    // Layout tokens live in the same layer on purpose: spacing scales with the theme's
    // density, so they are not colours and are not expected to parse as one.
    const dimensions = new Set([
      '--s-rail-w',
      '--s-content-max',
      '--s-page-pad',
      '--s-bar-h',
      '--s-row-h',
      '--s-row-h-tight',
      '--s-lift',
      '--s-pane-w',
      '--s-chrome-h',
      '--s-tabs-h',
    ]);
    // Elevation is the one value that is neither: a visual container sits one hair above
    // the canvas with a shadow, and a shadow is a list of offsets and a colour.
    const elevations = new Set(['--s-visual-shadow']);
    for (const [theme, scope] of Object.entries(themes)) {
      for (const name of scope.keys()) {
        if (elevations.has(name)) {
          expect(resolve(name, scope), `${theme} ${name}`).toMatch(/px/);
          continue;
        }
        if (dimensions.has(name)) {
          expect(resolve(name, scope), `${theme} ${name}`).toMatch(/px|rem|%|ch/);
          continue;
        }
        expect(() => colour(name, scope), `${theme} ${name}`).not.toThrow();
      }
    }
  });
});

/** Every text pair the product renders. 4.5:1 is the AA bar for normal text. */
const TEXT_PAIRS: [string, string][] = [
  ['--s-ink', '--s-ground'],
  ['--s-ink', '--s-ground-raised'],
  ['--s-ink', '--s-ground-sunken'],
  ['--s-ink', '--s-ground-hover'],
  ['--s-ink', '--s-ground-selected'],
  ['--s-ink-secondary', '--s-ground'],
  ['--s-ink-secondary', '--s-ground-hover'],
  ['--s-ink-tertiary', '--s-ground'],
  ['--s-ink-tertiary', '--s-ground-sunken'],
  ['--s-ink-quaternary', '--s-ground'],
  ['--s-ink-inverse', '--s-ground-inverse'],
  ['--s-ink-inverse-secondary', '--s-ground-inverse'],
  ['--s-accent-ink', '--s-accent'],
  ['--s-good', '--s-ground'],
  ['--s-warn', '--s-ground'],
  ['--s-bad', '--s-ground'],
  ['--s-info', '--s-ground'],
  ['--s-ink', '--s-good-soft'],
  ['--s-ink', '--s-warn-soft'],
  ['--s-ink', '--s-bad-soft'],
  ['--s-ink', '--s-info-soft'],
  ['--s-ink', '--s-accent-soft'],
];

/** Data marks and focus rings: 3:1 against their ground is the AA bar. */
const MARK_PAIRS: [string, string][] = [
  ['--s-series-1', '--s-ground'],
  ['--s-series-2', '--s-ground'],
  ['--s-series-3', '--s-ground'],
  ['--s-series-4', '--s-ground'],
  ['--s-series-5', '--s-ground'],
  ['--s-series-6', '--s-ground'],
  ['--s-focus', '--s-ground'],
  ['--s-chart-axis', '--s-ground'],
];

describe('contrast, both themes', () => {
  for (const theme of ['light', 'dark'] as const) {
    const scope = themes[theme];

    it(`${theme}: text pairs clear 4.5:1`, () => {
      const failures: string[] = [];
      for (const [ink, ground] of TEXT_PAIRS) {
        const background = colour(ground, scope);
        const foreground = flatten(colour(ink, scope), background);
        const ratio = contrastRatio(foreground, background);
        if (ratio < 4.5) failures.push(`${ink} on ${ground} = ${ratio.toFixed(2)}`);
      }
      expect(failures, failures.join('\n')).toEqual([]);
    });

    it(`${theme}: data marks and focus clear 3:1`, () => {
      const failures: string[] = [];
      for (const [mark, ground] of MARK_PAIRS) {
        const background = colour(ground, scope);
        const foreground = flatten(colour(mark, scope), background);
        const ratio = contrastRatio(foreground, background);
        if (ratio < 3) failures.push(`${mark} on ${ground} = ${ratio.toFixed(2)}`);
      }
      expect(failures, failures.join('\n')).toEqual([]);
    });

    it(`${theme}: heat cell ink is legible on its own fill`, () => {
      for (let step = 0; step < 6; step += 1) {
        const background = colour(`--s-heat-${step}`, scope);
        const ink = flatten(colour(`--s-heat-ink-${step}`, scope), background);
        expect(contrastRatio(ink, background), `heat-${step}`).toBeGreaterThanOrEqual(4.5);
      }
    });

    it(`${theme}: hairlines are visible against the ground`, () => {
      const ground = colour('--s-ground', scope);
      for (const rule of ['--s-rule', '--s-rule-strong', '--s-rule-faint']) {
        expect(contrastRatio(colour(rule, scope), ground), rule).toBeGreaterThan(1.12);
      }
    });
  }

  it('light and dark are genuinely different grounds', () => {
    const lightGround = colour('--s-ground', themes.light);
    const darkGround = colour('--s-ground', themes.dark);
    expect(contrastRatio(lightGround, darkGround)).toBeGreaterThan(10);
  });
});
