"""BG/NBD: purchase frequency as a probabilistic model, not a ranking.

The model (Fader, Hardie and Lee, 2005) assumes two things about a customer:

* while alive, transactions arrive as a Poisson process with rate ``lambda``,
  and ``lambda`` varies across customers as a Gamma(``r``, ``alpha``);
* after any transaction the customer drops out with probability ``p``, and
  ``p`` varies as Beta(``a``, ``b``).

That gives, per customer, the two quantities a retention decision needs:
``P(alive)`` now, and the expected number of purchases in the next ``t`` days.

The likelihood below is the closed form, integrated over both mixing
distributions. It is written out rather than imported because the whole point of
this rebuild is that the numbers can be checked: ``tests/test_clv_math.py``
compares it against a double numerical integral over the same two densities, and
compares the predictions against a simulation from the fitted parameters. If the
algebra here is wrong, those tests say so.

Notation: ``x`` repeat purchases, ``t_x`` days from first to last purchase,
``T`` days from first purchase to the observation cutoff, ``t`` the horizon.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.optimize import minimize
from scipy.special import gammaincinv, gammaln, hyp1f1, roots_legendre

#: Parameters are fitted in log space so the optimiser cannot walk into a
#: negative rate or a negative shape, which is where a constrained fit goes to
#: die quietly.
PARAMETERS = ("r", "alpha", "a", "b")

DEFAULT_START = (0.2, 5.0, 0.5, 2.0)

#: Bounds in log space. Wide enough not to bind on this data, narrow enough that
#: a diverging optimiser fails loudly instead of returning a number.
BOUNDS = ((-6.0, 6.0), (-6.0, 10.0), (-6.0, 6.0), (-6.0, 6.0))


@dataclass(frozen=True)
class BgnbdFit:
    r: float
    alpha: float
    a: float
    b: float
    log_likelihood: float
    customers: int
    iterations: int
    converged: bool

    def as_dict(self) -> dict:
        return {
            "r": self.r,
            "alpha": self.alpha,
            "a": self.a,
            "b": self.b,
            "log_likelihood": self.log_likelihood,
            "customers": self.customers,
            "iterations": self.iterations,
            "converged": self.converged,
        }


def _check(x, t_x, T):
    x = np.asarray(x, dtype="float64")
    t_x = np.asarray(t_x, dtype="float64")
    T = np.asarray(T, dtype="float64")
    return x, t_x, T


def log_likelihood(params, x, t_x, T) -> float:
    """Sum of log P(x, t_x | r, alpha, a, b) over customers.

    Two branches, because a customer is either still alive at ``T`` or dropped
    out right after their last purchase:

    * alive:  E_p[(1-p)^x]        * integral over lambda of  lambda^x t_x^(x-1) e^(-lambda T) / (x-1)!
    * dropped: E_p[(1-p)^(x-1) p] * integral over lambda of  lambda^x t_x^(x-1) e^(-lambda t_x) / (x-1)!

    and each lambda integral is
    ``alpha^r Gamma(r+x) / (Gamma(r) (x-1)! (alpha + X)^(r+x))`` with X = T or
    t_x respectively. Getting that X wrong is the classic way to write a
    likelihood that fits but is not the model, so both branches carry their own.
    """
    r, alpha, a, b = params
    x, t_x, T = _check(x, t_x, T)

    total = np.zeros_like(x)
    repeat = x > 0

    # x = 0: nothing happened, so there is only the alive branch and no t_x.
    total[~repeat] = r * (np.log(alpha) - np.log(alpha + T[~repeat]))

    if repeat.any():
        xr, txr, Tr = x[repeat], t_x[repeat], T[repeat]
        log_alive = gammaln(b + xr) - gammaln(b) + gammaln(a + b) - gammaln(a + b + xr)
        log_dropped = (
            gammaln(a + 1.0)
            + gammaln(b + xr - 1.0)
            + gammaln(a + b)
            - gammaln(a + b + xr)
            - gammaln(a)
            - gammaln(b)
        )
        common = (
            gammaln(r + xr)
            - gammaln(r)
            - gammaln(xr)
            + r * np.log(alpha)
            + (xr - 1.0) * np.log(np.maximum(txr, 1e-12))
        )
        term_alive = common + log_alive - (r + xr) * np.log(alpha + Tr)
        term_dropped = common + log_dropped - (r + xr) * np.log(alpha + txr)
        top = np.maximum(term_alive, term_dropped)
        total[repeat] = top + np.log(np.exp(term_alive - top) + np.exp(term_dropped - top))

    return float(np.sum(total))


def fit(x, t_x, T, start=DEFAULT_START, *, tolerance: float = 1e-10) -> BgnbdFit:
    """Maximum likelihood, from a fixed start, with a fixed optimiser.

    Fixed start, fixed bounds and a tight tolerance are what make the fit
    reproducible: the same rows produce the same parameters, which is a
    precondition for the artifact hash meaning anything.
    """
    x, t_x, T = _check(x, t_x, T)
    valid = (T > 0) & (x >= 0) & ((x == 0) | (t_x > 0))
    x, t_x, T = x[valid], t_x[valid], T[valid]
    if len(x) == 0:
        raise ValueError("bgnbd: no customers with a usable purchase history")

    def objective(theta):
        params = np.exp(theta)
        value = log_likelihood(params, x, t_x, T)
        return -value if np.isfinite(value) else 1e10

    result = minimize(
        objective,
        np.log(np.asarray(start, dtype="float64")),
        method="L-BFGS-B",
        bounds=BOUNDS,
        options={"maxiter": 5000, "ftol": tolerance, "gtol": 1e-8},
    )
    r, alpha, a, b = (float(v) for v in np.exp(result.x))
    return BgnbdFit(
        r=r,
        alpha=alpha,
        a=a,
        b=b,
        log_likelihood=float(-result.fun),
        customers=int(len(x)),
        iterations=int(result.nit),
        converged=bool(result.success),
    )


def probability_alive(fit_: BgnbdFit, x, t_x, T) -> np.ndarray:
    """P(customer is still active at T | their history)."""
    x, t_x, T = _check(x, t_x, T)
    out = np.ones_like(x)
    repeat = x > 0
    if repeat.any():
        xr, txr, Tr = x[repeat], t_x[repeat], T[repeat]
        ratio = (fit_.a / (fit_.b + xr - 1.0)) * np.power(
            (fit_.alpha + Tr) / (fit_.alpha + txr), fit_.r + xr
        )
        out[repeat] = 1.0 / (1.0 + ratio)
    return out


def expected_purchases(fit_: BgnbdFit, x, t_x, T, horizon: float, *, nodes: int = 64) -> np.ndarray:
    """E[purchases in (T, T+horizon]] per customer, by quadrature over the posterior.

    Derivation, because this is the number a decision is sized from.

    Given (lambda, p), the number of purchases in a window of length ``h`` is
    Poisson with rate ``lambda h``, except that the customer drops out after any
    purchase with probability ``p``. Summing the geometric survival over the
    Poisson probabilities collapses to a closed form::

        E[N | lambda, p] = lambda * h * exp(-lambda * h * p)

    The posterior of (lambda, p) given a history is a two-part mixture: either
    the customer is still alive at ``T``, in which case
    lambda ~ Gamma(r + x, alpha + T) and p ~ Beta(a, b + x), or they dropped out
    at ``t_x`` and buy nothing more. The weight on the first part is
    ``P(alive)``. Integrating ``p`` out of the exponential gives a confluent
    hypergeometric, and the remaining integral over ``lambda`` is a Gamma
    expectation, which Gauss-Laguerre quadrature evaluates exactly for a
    polynomial and very well for this integrand.

    The published BG/NBD paper has a closed form for this too, with a Gauss
    hypergeometric factor. It is not used here: it is easy to transcribe with a
    sign wrong and impossible to notice, and the quadrature is checkable against
    a simulation (``tests/test_clv_math.py`` does exactly that).
    """
    x, t_x, T = _check(x, t_x, T)
    x = x.astype("int64")
    alive = probability_alive(fit_, x, t_x, T)
    r, alpha, a, b = fit_.r, fit_.alpha, fit_.a, fit_.b

    out = np.zeros_like(T, dtype="float64")
    for x_value in np.unique(x):
        mask = x == x_value
        shape = r + x_value
        beta_a = a
        beta_b = b + x_value
        beta_sum = beta_a + beta_b
        grid, weights = _gamma_quantile_nodes(nodes, shape)
        rate = alpha + T[mask]  # per customer: the posterior rate scale
        lam = grid[None, :] / rate[:, None]
        hyper = hyp1f1(beta_a, beta_sum, -lam * horizon)
        integral = np.sum(weights[None, :] * lam * hyper, axis=1)
        out[mask] = alive[mask] * horizon * integral
    return out


_NODES: dict = {}


def _gamma_quantile_nodes(nodes: int, shape: float):
    """Quadrature nodes for E[f(X)], X ~ Gamma(shape, 1), for any shape.

    Gauss-Laguerre is the textbook choice and it is unusable here: its weights
    are of order Gamma(shape), which overflows a float for a customer with a few
    hundred purchases, and the largest customers are exactly the ones a CLV
    number is read for. Instead the unit interval is cut with Gauss-Legendre and
    each point is pushed through the Gamma quantile function, which is the same
    integral with the weight absorbed into the substitution:

        E[f(X)] = integral_0^1 f(F^-1(u)) du
    """
    key = (nodes, round(float(shape), 12))
    if key not in _NODES:
        z, w = roots_legendre(nodes)
        u = 0.5 * (1.0 + z)
        _NODES[key] = (gammaincinv(shape, u), 0.5 * w)
    return _NODES[key]
