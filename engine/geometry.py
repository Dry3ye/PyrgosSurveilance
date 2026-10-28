"""Ground-plane geometry: homography estimation and metric distance.

Every distance the product asserts comes through here. The rule layer refuses to fire inside its
own error band (``engine._eval_edge``), so the error band has to be *measured*, not assumed --
that is what this module produces and what ``tools/calibrate.py`` reports to an installer.

The estimator is a normalised DLT solved with a Jacobi eigen-decomposition of the 9x9 normal
matrix. No numpy: the deployable artefact is a single-file edge process, and a 9x9 symmetric
eigenproblem converges in a handful of sweeps.

Calibration quality is reported as **leave-one-out RMS error in metres**, not as the residual of
the points that were used to fit. A fit residual always looks good; it is the held-out error that
tells you whether the camera can support a 1.5 m proximity rule.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field


class DegenerateCalibration(ValueError):
    """The control points cannot determine a homography."""


# --------------------------------------------------------------------------------------
# Linear algebra: 9x9 symmetric eigen-decomposition
# --------------------------------------------------------------------------------------


def _identity(n: int) -> list[list[float]]:
    return [[1.0 if i == j else 0.0 for j in range(n)] for i in range(n)]


def _jacobi_eigen(matrix: list[list[float]], max_sweeps: int = 60, tol: float = 1e-14):
    """Eigen-decomposition of a real symmetric matrix by cyclic Jacobi rotations.

    Returns (eigenvalues, eigenvectors) where ``eigenvectors[j][i]`` is component ``j`` of
    eigenvector ``i``.
    """
    n = len(matrix)
    a = [row[:] for row in matrix]
    v = _identity(n)

    for _ in range(max_sweeps):
        off = 0.0
        for p in range(n - 1):
            for q in range(p + 1, n):
                off += a[p][q] * a[p][q]
        if off < tol:
            break

        for p in range(n - 1):
            for q in range(p + 1, n):
                apq = a[p][q]
                if abs(apq) < 1e-18:
                    continue
                theta = (a[q][q] - a[p][p]) / (2.0 * apq)
                sign = 1.0 if theta >= 0 else -1.0
                t = sign / (abs(theta) + math.sqrt(theta * theta + 1.0))
                c = 1.0 / math.sqrt(t * t + 1.0)
                s = t * c

                app, aqq = a[p][p], a[q][q]
                a[p][p] = app - t * apq
                a[q][q] = aqq + t * apq
                a[p][q] = a[q][p] = 0.0

                for k in range(n):
                    if k == p or k == q:
                        continue
                    akp, akq = a[k][p], a[k][q]
                    a[k][p] = a[p][k] = c * akp - s * akq
                    a[k][q] = a[q][k] = s * akp + c * akq

                for k in range(n):
                    vkp, vkq = v[k][p], v[k][q]
                    v[k][p] = c * vkp - s * vkq
                    v[k][q] = s * vkp + c * vkq

    eigenvalues = [a[i][i] for i in range(n)]
    return eigenvalues, v


# --------------------------------------------------------------------------------------
# Homography
# --------------------------------------------------------------------------------------


Point = tuple[float, float]


def _normalise(points: list[Point]) -> tuple[list[Point], list[list[float]], list[list[float]]]:
    """Hartley normalisation: centroid at origin, mean distance sqrt(2).

    Without it the DLT normal matrix is hopelessly conditioned at construction-site scales
    (metres versus thousands of pixels) and the solution is dominated by rounding.
    """
    n = len(points)
    cx = sum(p[0] for p in points) / n
    cy = sum(p[1] for p in points) / n
    mean_dist = sum(math.hypot(p[0] - cx, p[1] - cy) for p in points) / n
    if mean_dist <= 1e-12:
        raise DegenerateCalibration("all control points are coincident")
    scale = math.sqrt(2.0) / mean_dist

    T = [[scale, 0.0, -scale * cx], [0.0, scale, -scale * cy], [0.0, 0.0, 1.0]]
    moved = [((p[0] - cx) * scale, (p[1] - cy) * scale) for p in points]
    return moved, T, _invert_3x3(T)


def _invert_3x3(m: list[list[float]]) -> list[list[float]]:
    a, b, c = m[0]
    d, e, f = m[1]
    g, h, i = m[2]
    det = a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g)
    if abs(det) < 1e-18:
        raise DegenerateCalibration("degenerate normalisation matrix")
    inv = [
        [(e * i - f * h) / det, (c * h - b * i) / det, (b * f - c * e) / det],
        [(f * g - d * i) / det, (a * i - c * g) / det, (c * d - a * f) / det],
        [(d * h - e * g) / det, (b * g - a * h) / det, (a * e - b * d) / det],
    ]
    return inv


def _matmul3(a: list[list[float]], b: list[list[float]]) -> list[list[float]]:
    return [[sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)] for i in range(3)]


def _convex_hull_area(points: list[Point]) -> float:
    """Convex hull area, used to reject control-point sets that cannot constrain a plane."""
    pts = sorted(set(points))
    if len(pts) < 3:
        return 0.0

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower: list[Point] = []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    upper: list[Point] = []
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    hull = lower[:-1] + upper[:-1]
    if len(hull) < 3:
        return 0.0
    area = 0.0
    for i in range(len(hull)):
        x1, y1 = hull[i]
        x2, y2 = hull[(i + 1) % len(hull)]
        area += x1 * y2 - x2 * y1
    return abs(area) / 2.0


def solve_homography(image_points: list[Point], ground_points: list[Point]) -> list[list[float]]:
    """Least-squares homography mapping image pixels to ground metres.

    Both sets are normalised first; the result is denormalised back to pixel/metre units.
    Raises ``DegenerateCalibration`` for collinear, coincident or too-few points.
    """
    if len(image_points) != len(ground_points):
        raise DegenerateCalibration("image and ground point lists differ in length")
    if len(image_points) < 4:
        raise DegenerateCalibration(f"need >= 4 control points, got {len(image_points)}")
    if _convex_hull_area(ground_points) < 1e-6:
        raise DegenerateCalibration(
            "ground control points are collinear or coincident -- a plane needs at least "
            "three non-collinear points, and four to check the solve"
        )

    img_n, T_img, _ = _normalise(image_points)
    gnd_n, _, T_gnd_inv = _normalise(ground_points)

    # Build the 2N x 9 DLT design matrix implicitly as its 9x9 normal matrix.
    ata = [[0.0] * 9 for _ in range(9)]
    for (x, y), (X, Y) in zip(img_n, gnd_n):
        r1 = [-x, -y, -1.0, 0.0, 0.0, 0.0, X * x, X * y, X]
        r2 = [0.0, 0.0, 0.0, -x, -y, -1.0, Y * x, Y * y, Y]
        for r in (r1, r2):
            for i in range(9):
                ri = r[i]
                if ri == 0.0:
                    continue
                row = ata[i]
                for j in range(i, 9):
                    row[j] += ri * r[j]

    for i in range(9):
        for j in range(i):
            ata[i][j] = ata[j][i]

    eigenvalues, eigenvectors = _jacobi_eigen(ata)
    best = min(range(9), key=lambda i: eigenvalues[i])
    h_norm = [eigenvectors[j][best] for j in range(9)]

    # A configuration determines a homography only if the null space is one-dimensional.
    # A two-dimensional null space (two near-zero eigenvalues) means the points do not
    # constrain the plane -- typically all four on one line, or on one edge of the yard.
    ordered = sorted(eigenvalues)
    largest = max(ordered[-1], 1e-12)
    if ordered[1] <= 1e-9 * largest:
        raise DegenerateCalibration(
            "control-point configuration is degenerate: the points do not span two dimensions. "
            "Spread them across the coverage area rather than along one edge or one line"
        )

    H_norm = [h_norm[0:3], h_norm[3:6], h_norm[6:9]]
    # X_n = H_n . x_n, with x_n = T_img . x and X_n = T_gnd . X, so X = T_gnd^-1 . H_n . T_img . x
    H = _matmul3(T_gnd_inv, _matmul3(H_norm, T_img))
    if abs(H[2][2]) > 1e-12:
        H = [[v / H[2][2] for v in row] for row in H]
    return H


def apply_homography(H: list[list[float]], x: float, y: float) -> Point:
    denom = H[2][0] * x + H[2][1] * y + H[2][2]
    if abs(denom) < 1e-12:
        raise DegenerateCalibration("point maps to infinity under this homography")
    X = (H[0][0] * x + H[0][1] * y + H[0][2]) / denom
    Y = (H[1][0] * x + H[1][1] * y + H[1][2]) / denom
    return (X, Y)


# --------------------------------------------------------------------------------------
# Calibration report
# --------------------------------------------------------------------------------------


@dataclass
class CalibrationReport:
    homography: list[list[float]]
    points: list[dict]
    fit_rms_m: float
    loo_rms_m: float
    loo_max_m: float
    worst_index: int | None
    warnings: list[str] = field(default_factory=list)
    held_out: bool = True
    outlier_index: int | None = None

    @property
    def error_is_lower_bound(self) -> bool:
        """True when the reported error came from the points used to fit.

        With exactly four control points there is nothing to hold out, so the residual is a
        lower bound on the true error. It is reported anyway -- an optimistic number that is
        labelled as such is more useful to an installer than no number.
        """
        return not self.held_out

    @property
    def sigma_m(self) -> float:
        """The number to put in the site file: held-out error, not fit error."""
        return self.loo_rms_m

    def rules_enabled(self, max_sigma_m: float = 0.5) -> bool:
        return self.loo_rms_m <= max_sigma_m

    def verdict(self, max_sigma_m: float = 0.5) -> str:
        if self.loo_rms_m <= 0.35:
            return "excellent"
        if self.loo_rms_m <= max_sigma_m:
            return "usable"
        if self.loo_rms_m <= 1.0:
            return "observation-only"
        return "not calibrated"


def _rms(values: list[float]) -> float:
    return math.sqrt(sum(v * v for v in values) / len(values)) if values else float("nan")


# A survey whose own in-sample residual is already this large is suspect even before the
# out-of-sample check, because 4-8 parameters cannot absorb an error that big on 6-8 points.
FIT_SUSPICIOUS_M = 0.10
# How completely the fit must collapse when one point is dropped, to call that point wrong.
COLLAPSE_RATIO = 0.25


def _outlier_index(
    image_points: list[Point],
    ground_points: list[Point],
    fit_errors: list[float],
) -> tuple[int, float] | None:
    """Identify a single grossly mis-measured control point, or decline to guess.

    A wrong control point does not stand out in the residual list -- least squares distributes
    its error across the fit. What it does do is *poison* the fit: drop it, and every remaining
    point snaps to near-zero error. So the test is whether excluding one point collapses the
    fit while excluding any other point does not.

    This deliberately returns None rather than a best guess when the evidence is not clear. A
    tool that confidently names the wrong point costs an installer an hour on a ladder and a
    day of trust.
    """
    if len(image_points) < 5:
        return None
    fit_rms = _rms(fit_errors)
    if fit_rms < FIT_SUSPICIOUS_M:
        return None  # nothing looks broken in the first place

    scores: list[float | None] = []
    for i in range(len(image_points)):
        kept_img = [p for j, p in enumerate(image_points) if j != i]
        kept_gnd = [p for j, p in enumerate(ground_points) if j != i]
        try:
            H_i = solve_homography(kept_img, kept_gnd)
        except DegenerateCalibration:
            scores.append(None)
            continue
        errs = []
        for j in range(len(image_points)):
            if j == i:
                continue
            px, py = apply_homography(H_i, image_points[j][0], image_points[j][1])
            errs.append(math.hypot(px - ground_points[j][0], py - ground_points[j][1]))
        scores.append(_rms(errs) / fit_rms)

    ranked = sorted((v, i) for i, v in enumerate(scores) if v is not None)
    if not ranked or len(ranked) < 2:
        return None
    best_score, best_index = ranked[0]
    second_score = ranked[1][0]
    if best_score <= COLLAPSE_RATIO and second_score > 2.0 * best_score:
        return best_index, best_score * fit_rms
    return None


def calibrate(
    image_points: list[Point],
    ground_points: list[Point],
    labels: list[str] | None = None,
) -> CalibrationReport:
    """Solve a homography and report honest error statistics.

    Leave-one-out is used rather than a fixed train/test split so that a 5-8 point survey --
    what an installer will actually do -- produces a defensible error estimate. With exactly
    four points there is nothing to hold out, and the report says so instead of pretending.
    """
    H = solve_homography(image_points, ground_points)
    labels = labels or [f"p{i + 1}" for i in range(len(image_points))]

    rows: list[dict] = []
    fit_errors: list[float] = []
    for (x, y), (X, Y), label in zip(image_points, ground_points, labels):
        px, py = apply_homography(H, x, y)
        err = math.hypot(px - X, py - Y)
        fit_errors.append(err)
        rows.append(
            {
                "label": label,
                "image": (x, y),
                "ground": (X, Y),
                "fit_error_m": round(err, 3),
                "loo_error_m": None,
            }
        )

    held_out = len(image_points) >= 5
    loo_errors: list[float] = []
    for i in range(len(image_points)) if held_out else ():
        kept_img = [p for j, p in enumerate(image_points) if j != i]
        kept_gnd = [p for j, p in enumerate(ground_points) if j != i]
        try:
            H_loo = solve_homography(kept_img, kept_gnd)
            px, py = apply_homography(H_loo, image_points[i][0], image_points[i][1])
            err = math.hypot(px - ground_points[i][0], py - ground_points[i][1])
        except DegenerateCalibration:
            err = float("inf")
        loo_errors.append(err)
        rows[i]["loo_error_m"] = round(err, 3) if math.isfinite(err) else None

    finite = [e for e in loo_errors if math.isfinite(e)]
    if held_out and finite:
        loo_rms = _rms(finite)
        loo_max = max(finite)
        worst_index = max(range(len(loo_errors)), key=lambda i: loo_errors[i])
    else:
        # Four points, or every held-out solve was degenerate: fall back to the fit residual
        # and label it, rather than reporting an infinity.
        loo_rms = _rms(fit_errors)
        loo_max = max(fit_errors) if fit_errors else float("nan")
        worst_index = max(range(len(fit_errors)), key=lambda i: fit_errors[i])
        held_out = False

    outlier = _outlier_index(image_points, ground_points, fit_errors) if held_out else None
    outlier_index = outlier[0] if outlier else None
    outlier_refit_m = outlier[1] if outlier else None

    warnings: list[str] = []
    if held_out and len(finite) != len(loo_errors):
        warnings.append("some leave-one-out solves were degenerate; increase and spread the points")
    if outlier_index is not None:
        warnings.append(
            f"control point '{labels[outlier_index]}' looks mis-measured: without it the other "
            f"points fit to {outlier_refit_m:.2f} m, against {_rms(fit_errors):.2f} m with it. "
            "Re-measure it before trusting any distance in this frame."
        )
    if len(image_points) == 4:
        warnings.append(
            "4 points is the mathematical minimum and leaves nothing to hold out, so the error "
            "above is a lower bound. Add 2-4 spread points before trusting it."
        )
    if _convex_hull_area(ground_points) < 25.0:
        warnings.append(
            "control points span less than 5x5 m. Extrapolation error outside that box will be "
            "much worse than the reported error."
        )

    return CalibrationReport(
        homography=H,
        points=rows,
        fit_rms_m=_rms(fit_errors),
        loo_rms_m=loo_rms,
        loo_max_m=loo_max,
        worst_index=worst_index,
        warnings=warnings,
        held_out=held_out,
        outlier_index=outlier_index,
    )


# --------------------------------------------------------------------------------------
# Distances on the ground plane
# --------------------------------------------------------------------------------------


def point_segment_distance(p: Point, a: Point, b: Point) -> float:
    ax, ay = a
    bx, by = b
    px, py = p
    dx, dy = bx - ax, by - ay
    denom = dx * dx + dy * dy
    if denom < 1e-18:
        return math.hypot(px - ax, py - ay)
    t = ((px - ax) * dx + (py - ay) * dy) / denom
    t = max(0.0, min(1.0, t))
    cx, cy = ax + t * dx, ay + t * dy
    return math.hypot(px - cx, py - cy)


def polyline_distance(p: Point, points: list[Point], closed: bool = False) -> float:
    """Shortest distance from ``p`` to a polyline (or polygon boundary when ``closed``)."""
    if len(points) < 2:
        if len(points) == 1:
            return math.hypot(p[0] - points[0][0], p[1] - points[0][1])
        return float("inf")
    pairs = list(zip(points, points[1:]))
    if closed:
        pairs.append((points[-1], points[0]))
    return min(point_segment_distance(p, a, b) for a, b in pairs)


def point_in_polygon(p: Point, polygon: list[Point]) -> bool:
    """Ray casting. Points on an edge are reported inside, which is the safe default for
    exclusion zones: a person straddling the line is treated as having entered."""
    if len(polygon) < 3:
        return False
    x, y = p
    inside = False
    n = len(polygon)
    for i in range(n):
        x1, y1 = polygon[i]
        x2, y2 = polygon[(i + 1) % n]
        if point_segment_distance(p, (x1, y1), (x2, y2)) < 1e-9:
            return True
        if (y1 > y) != (y2 > y):
            x_at = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if x < x_at:
                inside = not inside
    return inside


def format_homography(H: list[list[float]], indent: str = "  ") -> str:
    lines = ["homography:"]
    for row in H:
        lines.append(indent + "  - [" + ", ".join(f"{v:.6f}" for v in row) + "]")
    return "\n".join(lines)
