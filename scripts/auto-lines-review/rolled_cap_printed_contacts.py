"""Optional printed-right variant of the independently frozen bilateral strip estimator."""

import numpy as np
from rolled_cap_corroboration import _native_detail, corroborate


def corroborate_printed(rgb, left_row, right_row, *, check_opposite_foot=True):
    """Same input / output coordinates as corroborate. All source contacts must resolve.

    The two tape endpoints must be independently observable on the printed right arm.
    On a guide-defined station, absence of a measurable remote foot strip is allowed.
    A reliably localized foot materially displaced from the seed still blocks the route.
    """
    strict = corroborate(rgb, left_row, right_row)
    contacts = strict.get("contacts")
    if contacts is None:
        return strict
    failures = []
    for side, row in [("left", left_row), ("right", right_row)]:
        width = float(np.linalg.norm(np.diff(np.asarray(row["pathPx"]), axis=0)))
        drift_limit = max(3.0, 0.08 * width)
        for i, owner in enumerate(("outer", "inner")):
            for kind in ("tip", "foot"):
                key = side + "-" + kind + "-" + owner
                seed = (row["pathPx"] if kind == "tip" else row["footPx"])[i]
                detail = _native_detail(rgb, seed, width)
                if detail < 4.0:
                    failures.append(key + " limited native photographic detail")
                fit = contacts[key]
                if fit is None:
                    if side == "right" and kind == "tip":
                        failures.append(key + " missing printed endpoint strip fit")
                    continue
                location = np.asarray(fit["point"])
                measurable = fit["amplitude"] >= 6.0
                displacement = float(np.linalg.norm(location - seed))
                within_photo = bool(
                    np.all(location >= 0) and np.all(location < rgb.shape[1::-1])
                )
                if (
                    kind == "foot"
                    and (side == "right" or check_opposite_foot)
                    and measurable
                    and (not within_photo or displacement > drift_limit)
                ):
                    failures.append(
                        key + " measurable junction conflicts with foot anchor"
                    )
                if (
                    side == "right"
                    and kind == "tip"
                    and (
                        not within_photo
                        or not measurable
                        or displacement > drift_limit
                        or fit["distance"] > max(2.5, 0.05 * width)
                        or fit["polarity"] < 0.25
                        or fit["local"] < 5
                        or fit["contrastRatio"] < 1 / 3
                    )
                ):
                    failures.append(
                        key + " printed tape end lacks independent corroboration"
                    )
    ok = not failures
    return dict(
        accepted=ok,
        reason="both printed tape ends corroborated" if ok else failures[0],
        failures=failures,
        routePx=[
            contacts["right-tip-" + owner]["point"] for owner in ("outer", "inner")
        ]
        if ok
        else None,
        strictAccepted=strict["accepted"],
        strictFailures=strict["failures"],
        contacts=contacts,
    )
