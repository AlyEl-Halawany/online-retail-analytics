"""The model registry, its gate and its drift, as read by an operator.

Three questions, three addresses: which version is scoring tonight, why the
registry decided what it decided, and whether the population has moved away from
the window that version was trained on.

Reads take ``ops:read``: a model version is an operational fact, not customer
data, and every response here is aggregate. Promotion takes ``ops:admin``,
because it changes what every customer's number means from the next run on, and
it writes an audit row. It cannot bypass the gate: the registry refuses to
promote a version whose own verdict was not "promoted".
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request

from api.repositories import model_view
from api.repositories import models as model_repo
from auth.roles import Action, Principal

from ..deps import AppState, audit_sink, get_state, require
from ..errors import ApiError
from ..schemas import (
    ModelDrift,
    ModelDriftHistory,
    ModelOverview,
    ModelPromoted,
    ModelVersionDetail,
)

router = APIRouter(tags=["models"])

NONE_LEVEL = {"x-data-level": "none"}


@router.get("/models", response_model=ModelOverview, openapi_extra=NONE_LEVEL)
def list_models(
    limit: int = Query(20, ge=1, le=100),
    state: AppState = Depends(get_state),
    principal: Principal = Depends(require(Action.OPS_READ)),
) -> ModelOverview:
    """What is live, what was tried, what the gate is, and where drift stands."""
    return ModelOverview.model_validate(model_view.overview(state.db, limit=limit))


@router.get("/models/promoted", response_model=ModelPromoted, openapi_extra=NONE_LEVEL)
def promoted_model(
    state: AppState = Depends(get_state),
    principal: Principal = Depends(require(Action.OPS_READ)),
) -> ModelPromoted:
    """The version the worker will score with, or a stated reason there is none."""
    live = model_repo.promoted(state.db)
    drift = model_repo.latest_drift(state.db)
    warnings: list[str] = []
    if live is None:
        warnings.append(
            "no version is promoted: the worker is scoring with the rule-based source, "
            "and these scores are not model output"
        )
    elif drift is None:
        warnings.append(
            f"{live['model_version']} has no drift reading yet; drift is written by a "
            "scoring run under that version"
        )
    return ModelPromoted.model_validate(
        {
            "promoted": model_view.detail(live),
            "drift": model_view.drift_view(drift) if drift else None,
            "warnings": warnings,
        }
    )


@router.get("/models/drift", response_model=ModelDrift, openapi_extra=NONE_LEVEL)
def latest_drift(
    model_version: str | None = Query(None, description="defaults to the promoted version"),
    state: AppState = Depends(get_state),
    principal: Principal = Depends(require(Action.OPS_READ)),
) -> ModelDrift:
    """The most recent drift reading, with the thresholds it was judged against.

    The status is computed from the maximum of the per-feature PSI and the
    prediction PSI. ``watch`` and ``alert`` are the bands in ``thresholds``; the
    numbers are still served in either band, because a drift warning is a reason
    to read the scores with care, not a reason to hide them.
    """
    row = model_repo.latest_drift(state.db, model_version)
    if row is None:
        raise ApiError(
            404,
            "not_found",
            "no drift has been recorded for "
            + (model_version or "the promoted version"),
            detail={"reason": "no_drift_row"},
        )
    return ModelDrift.model_validate(model_view.drift_view(row))


@router.get("/models/drift/history", response_model=ModelDriftHistory, openapi_extra=NONE_LEVEL)
def drift_history(
    model_version: str | None = Query(None),
    limit: int = Query(30, ge=1, le=200),
    state: AppState = Depends(get_state),
    principal: Principal = Depends(require(Action.OPS_READ)),
) -> ModelDriftHistory:
    """The series, newest first, so a page can draw the trend without a second call."""
    return ModelDriftHistory.model_validate(
        model_view.drift_history(state.db, model_version=model_version, limit=limit)
    )


@router.get("/models/{model_version}", response_model=ModelVersionDetail, openapi_extra=NONE_LEVEL)
def get_model(
    model_version: str,
    state: AppState = Depends(get_state),
    principal: Principal = Depends(require(Action.OPS_READ)),
) -> ModelVersionDetail:
    """One version in full: metrics, incumbent, gate, decision and artifact."""
    row = model_repo.get(state.db, model_version)
    if row is None:
        raise ApiError(
            404, "not_found", f"no model version {model_version}", detail={"reason": "unknown_model"}
        )
    return ModelVersionDetail.model_validate(model_view.detail(row))


@router.post(
    "/models/{model_version}/promote",
    response_model=ModelVersionDetail,
    openapi_extra=NONE_LEVEL,
)
def promote_model(
    model_version: str,
    request: Request,
    state: AppState = Depends(get_state),
    principal: Principal = Depends(require(Action.OPS_ADMIN)),
) -> ModelVersionDetail:
    """Make a version the one the worker scores with, from the next run on.

    Only a version whose own gate verdict was "promoted" can be promoted. A
    candidate that lost cannot be talked past its gate here; that is the point of
    recording the verdict in the first place.
    """
    audit = audit_sink(request, state, principal)
    try:
        row = model_repo.promote(
            state.db, model_version, actor=principal.user_id
        )
    except KeyError:
        raise ApiError(
            404, "not_found", f"no model version {model_version}", detail={"reason": "unknown_model"}
        ) from None
    except ValueError as exc:
        audit.record(
            action="model:promote",
            resource_type="model_version",
            resource_id=model_version,
            outcome="denied",
            reason=str(exc),
        )
        raise ApiError(409, "conflict", str(exc), detail={"reason": "gate_refused"}) from None
    audit.record(
        action="model:promote",
        resource_type="model_version",
        resource_id=model_version,
        outcome="allowed",
        detail={
            "decision": row["decision"],
            "delta_auc": row["delta_auc"],
            "holdout_as_of": None if row["holdout_as_of"] is None else str(row["holdout_as_of"]),
        },
    )
    return ModelVersionDetail.model_validate(model_view.detail(row))
