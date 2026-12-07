import type { ForecastCandidate, ForecastReadModel } from '../contract';
import { FORECAST, money } from './dataset';

/**
 * The published forecast, as the API serves it.
 *
 * One artifact, one as-of date, and every number in it was produced by the model that won a
 * rolling-origin backtest on this series. The losing candidates travel with it, each with the
 * numbers from its own scoring design, because a model choice that cannot be inspected is
 * indistinguishable from a model choice that was assumed.
 *
 * Nothing here is computed in the browser: the points, the band and the errors are the
 * warehouse's own, and the band is the winner's empirical 80% error band, not a confidence
 * interval.
 */
export function buildForecast(): ForecastReadModel {
  const points = FORECAST.points.map((p) => ({
    horizon: p.horizon,
    targetMonth: p.target_month.slice(0, 7),
    point: money(p.point) ?? 0,
    low80: money(p.low_80) ?? 0,
    high80: money(p.high_80) ?? 0,
  }));

  const rejected: ForecastCandidate[] = FORECAST.rejected.map((c) => ({
    model: c.model,
    specification: c.specification,
    design: c.design,
    verdict: c.verdict,
    mae: c.mae ?? null,
    // The SARIMAX candidate reports its error as a percentage already; the rolling-origin
    // candidates report a fraction. Both land here as a percentage.
    mape: c.mape === undefined ? null : c.mape < 1 ? c.mape * 100 : c.mape,
    origins: c.origins ?? null,
  }));

  return {
    available: FORECAST.available,
    reason: FORECAST.available ? null : FORECAST.caveat,
    asOf: FORECAST.as_of,
    model: FORECAST.model,
    modelVersion: FORECAST.model_version,
    featureSetVersion: FORECAST.feature_set_version,
    trainingWindow: {
      start: FORECAST.training_window.start,
      end: FORECAST.training_window.end,
      completeMonths: FORECAST.training_window.complete_months,
    },
    intervalMethod: FORECAST.interval_method,
    backtest: FORECAST.backtest
      ? {
          method: FORECAST.backtest.method,
          origins: FORECAST.backtest.origins,
          mae: money(FORECAST.backtest.mae) ?? 0,
          mape: FORECAST.backtest.mape * 100,
          bias: money(FORECAST.backtest.bias) ?? 0,
        }
      : null,
    points,
    rejected,
    caveat: FORECAST.caveat,
    runId: FORECAST.run_id,
    computedAt: FORECAST.computed_at,
  };
}

/** The forecast's own month label, for a tile that has to name the month it projects. */
export function forecastMonthLabel(month: string): string {
  const NAMES = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  const [year, index] = month.split('-');
  return `${NAMES[Number(index) - 1] ?? ''} ${year}`;
}
