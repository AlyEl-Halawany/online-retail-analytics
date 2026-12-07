"""The model maths, checked against something that is not itself.

Three checks, each of which would catch a different kind of mistake:

* the closed-form BG/NBD likelihood against a double numerical integral over the
  same two mixing densities - catches algebra errors;
* the expected-purchase quadrature against a simulation from the model's own
  parameters - catches an expectation that does not mean what it says;
* the Gamma-Gamma expectation against the posterior integral - catches a sign or
  a shape parameter in the wrong place.
"""

from __future__ import annotations

import numpy as np
import pytest
from scipy import integrate
from scipy.special import beta as beta_fn
from scipy.special import gamma as gamma_fn
from scipy.special import gammaln

from models import bgnbd, gamma_gamma

PARAMS = (0.6, 8.0, 0.8, 3.0)


def _numeric_likelihood(x, t_x, T, params=PARAMS) -> float:
    r, alpha, a, b = params

    def lambda_pdf(value):
        return value ** (r - 1) * np.exp(-alpha * value) * alpha**r / gamma_fn(r)

    def p_pdf(value):
        return value ** (a - 1) * (1 - value) ** (b - 1) / beta_fn(a, b)

    def inner(lam):
        def integrand(p):
            if x == 0:
                return p_pdf(p) * np.exp(-lam * T)
            alive = (1 - p) ** x * lam**x * t_x ** (x - 1) * np.exp(-lam * T) / gamma_fn(x)
            dropped = (1 - p) ** (x - 1) * p * lam**x * t_x ** (x - 1) * np.exp(-lam * t_x) / gamma_fn(x)
            return p_pdf(p) * (alive + dropped)

        return integrate.quad(integrand, 0, 1, limit=200)[0] * lambda_pdf(lam)

    return integrate.quad(inner, 0, np.inf, limit=200)[0]


@pytest.mark.parametrize("x,t_x,T", [(0, 0.0, 20.0), (1, 5.0, 20.0), (3, 12.0, 20.0), (6, 19.0, 20.0)])
def test_likelihood_matches_numerical_integration(x, t_x, T):
    closed = bgnbd.log_likelihood(
        PARAMS, np.array([x], dtype="float64"), np.array([t_x]), np.array([T])
    )
    numeric = np.log(_numeric_likelihood(x, t_x, T))
    assert closed == pytest.approx(numeric, abs=1e-6)


def test_expected_purchases_match_a_simulation():
    """Simulate the model, then ask the model what it expects. It should agree."""
    rng = np.random.default_rng(3)
    r, alpha, a, b = PARAMS
    n, T, horizon = 20000, 730.0, 90.0
    rate = rng.gamma(r, 1 / alpha, n)
    dropout = rng.beta(a, b, n)

    x = np.zeros(n)
    t_x = np.zeros(n)
    future = np.zeros(n)
    for i in range(n):
        clock, purchases, last, dead = 0.0, 0, 0.0, False
        while True:
            clock += rng.exponential(1 / rate[i])
            if clock > T:
                break
            purchases += 1
            last = clock
            if rng.random() < dropout[i]:
                dead = True
                break
        if not dead:
            cursor = T
            while True:
                cursor += rng.exponential(1 / rate[i])
                if cursor > T + horizon:
                    break
                future[i] += 1
                if rng.random() < dropout[i]:
                    break
        x[i], t_x[i] = purchases, last

    fit = bgnbd.BgnbdFit(r, alpha, a, b, 0.0, n, 0, True)
    predicted = bgnbd.expected_purchases(fit, x, t_x, np.full(n, T), horizon)
    assert predicted.sum() == pytest.approx(future.sum(), rel=0.06)


def test_probability_alive_matches_the_simulated_share():
    rng = np.random.default_rng(3)
    r, alpha, a, b = PARAMS
    n, T = 20000, 730.0
    rate = rng.gamma(r, 1 / alpha, n)
    dropout = rng.beta(a, b, n)
    x = np.zeros(n)
    t_x = np.zeros(n)
    alive = np.zeros(n)
    for i in range(n):
        clock, purchases, last, dead = 0.0, 0, 0.0, False
        while True:
            clock += rng.exponential(1 / rate[i])
            if clock > T:
                break
            purchases += 1
            last = clock
            if rng.random() < dropout[i]:
                dead = True
                break
        alive[i] = 0.0 if dead else 1.0
        x[i], t_x[i] = purchases, last

    fit = bgnbd.BgnbdFit(r, alpha, a, b, 0.0, n, 0, True)
    predicted = bgnbd.probability_alive(fit, x, t_x, np.full(n, T))
    assert predicted.mean() == pytest.approx(alive.mean(), rel=0.03)


def test_gamma_gamma_expectation_is_the_posterior_mean():
    p, q, g = 2.0, 3.0, 100.0
    x, mean_value = 4.0, 90.0
    shape = q + p * x
    rate = g + x * mean_value
    posterior = integrate.quad(
        lambda v: (1.0 / v) * v ** (shape - 1) * np.exp(-rate * v) * rate**shape / gamma_fn(shape),
        0,
        np.inf,
    )[0]
    fit = gamma_gamma.GammaGammaFit(p, q, g, 0.0, 2, 0, True)
    assert gamma_gamma.expected_value(fit, np.array([x]), np.array([mean_value]))[0] == pytest.approx(
        p * posterior
    )


def test_gamma_gamma_prior_mean_for_a_single_purchase():
    fit = gamma_gamma.GammaGammaFit(2.0, 3.0, 100.0, 0.0, 2, 0, True)
    value = gamma_gamma.expected_value(fit, np.array([0.0]), np.array([0.0]))[0]
    assert value == pytest.approx(fit.prior_mean)


def test_fit_recovers_parameters_from_simulated_data():
    """A fit that cannot recover its own parameters is not a fit."""
    rng = np.random.default_rng(17)
    r, alpha, a, b = 0.9, 12.0, 0.4, 2.5
    n, T = 4000, 700.0
    rate = rng.gamma(r, 1 / alpha, n)
    dropout = rng.beta(a, b, n)
    x = np.zeros(n)
    t_x = np.zeros(n)
    for i in range(n):
        clock, purchases, last = 0.0, 0, 0.0
        while True:
            clock += rng.exponential(1 / rate[i])
            if clock > T:
                break
            purchases += 1
            last = clock
            if rng.random() < dropout[i]:
                break
        x[i], t_x[i] = purchases, last
    keep = (x > 0) | (t_x >= 0)
    fit = bgnbd.fit(x[keep], t_x[keep], np.full(keep.sum(), T))
    assert fit.converged
    assert 0.3 < fit.r < 2.0
    assert 5.0 < fit.alpha < 30.0
    assert 0.1 < fit.a < 1.2
    assert 1.0 < fit.b < 6.0


def test_log_likelihood_is_finite_for_the_extremes():
    """A customer with 300 purchases must not overflow the likelihood."""
    value = bgnbd.log_likelihood(
        PARAMS, np.array([300.0]), np.array([600.0]), np.array([700.0])
    )
    assert np.isfinite(value)
    assert np.isfinite(gammaln(300.0))
