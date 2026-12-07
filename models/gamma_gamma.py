"""Gamma-Gamma: what a customer's average order is worth, with uncertainty.

Fader and Hardie's model: an individual's transaction values are Gamma(p, nu)
with a rate ``nu`` that varies across customers as Gamma(q, gamma). The
conditional expectation is closed form:

    E[M | x, m_bar] = p (gamma + x m_bar) / (p x + q - 1)

where ``x`` is the number of observed transactions and ``m_bar`` their mean
value. That is derived from the posterior of ``nu``: given x observations with
mean m_bar, nu ~ Gamma(q + p x, gamma + x m_bar), and the next transaction's
value has expectation p E[1/nu] = p (gamma + x m_bar) / (q + p x - 1).

A customer with one transaction has no information about their own rate, so the
expectation collapses to the population prior mean, p gamma / (q - 1). That is
the honest answer for them, and it is why the model is fitted on repeat buyers
only: one observation carries no within-customer signal to fit.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.optimize import minimize
from scipy.special import gammaln

PARAMETERS = ("p", "q", "gamma")
DEFAULT_START = (2.0, 2.0, 100.0)
BOUNDS = ((-4.0, 6.0), (-4.0, 8.0), (-8.0, 14.0))


@dataclass(frozen=True)
class GammaGammaFit:
    p: float
    q: float
    gamma: float
    log_likelihood: float
    customers: int
    iterations: int
    converged: bool

    @property
    def prior_mean(self) -> float:
        return self.p * self.gamma / (self.q - 1.0) if self.q > 1.0 else float("nan")

    def as_dict(self) -> dict:
        return {
            "p": self.p,
            "q": self.q,
            "gamma": self.gamma,
            "log_likelihood": self.log_likelihood,
            "customers": self.customers,
            "iterations": self.iterations,
            "converged": self.converged,
            "prior_mean_transaction_value": self.prior_mean,
        }


def log_likelihood(params, x, mean_value) -> float:
    """Sum of log P(m_bar | x, p, q, gamma).

    The marginal of a Gamma mean given x Gamma observations has a closed form:
    m_bar ~ Gamma(p x, nu / x) marginalised over nu ~ Gamma(q, gamma) gives a
    Beta-prime shape. Written out in log space so the optimiser never sees an
    overflow.
    """
    p, q, gamma = params
    x = np.asarray(x, dtype="float64")
    mean_value = np.asarray(mean_value, dtype="float64")
    a = p * x
    total = (
        gammaln(a + q)
        - gammaln(a)
        - gammaln(q)
        + q * np.log(gamma)
        + a * np.log(x * mean_value)
        - (a + q) * np.log(gamma + x * mean_value)
    )
    return float(np.sum(total))


def fit(x, mean_value, start=DEFAULT_START, *, tolerance: float = 1e-10) -> GammaGammaFit:
    x = np.asarray(x, dtype="float64")
    mean_value = np.asarray(mean_value, dtype="float64")
    valid = (x >= 1) & (mean_value > 0)
    x, mean_value = x[valid], mean_value[valid]
    if len(x) < 2:
        raise ValueError("gamma-gamma: fewer than two repeat customers")

    def objective(theta):
        value = log_likelihood(np.exp(theta), x, mean_value)
        return -value if np.isfinite(value) else 1e10

    result = minimize(
        objective,
        np.log(np.asarray(start, dtype="float64")),
        method="L-BFGS-B",
        bounds=BOUNDS,
        options={"maxiter": 5000, "ftol": tolerance, "gtol": 1e-8},
    )
    p, q, gamma = (float(v) for v in np.exp(result.x))
    return GammaGammaFit(
        p=p,
        q=q,
        gamma=gamma,
        log_likelihood=float(-result.fun),
        customers=int(len(x)),
        iterations=int(result.nit),
        converged=bool(result.success),
    )


def expected_value(fit_: GammaGammaFit, x, mean_value) -> np.ndarray:
    """E[next transaction value | history], for every customer."""
    x = np.asarray(x, dtype="float64")
    mean_value = np.asarray(mean_value, dtype="float64")
    denominator = fit_.p * x + fit_.q - 1.0
    out = np.where(
        denominator > 0,
        fit_.p * (fit_.gamma + x * mean_value) / np.maximum(denominator, 1e-12),
        fit_.prior_mean,
    )
    # x == 0 carries no individual signal: fall back to the population prior.
    out = np.where(x >= 1, out, fit_.prior_mean)
    return out
