"""Road geometry shared by the renderer and display-only radar tracking. No graphics context required."""
from dataclasses import dataclass, field

import numpy as np

NEAR_X = 2.0              # m: just past the bottom edge of the view
MIN_LEAD_X = NEAR_X + 2.0  # m: closest visible lead sprite
CENTER_FROM_PROB, CENTER_FULL_PROB = 0.3, 0.6  # your lane's lines start to set the lane center, then set it alone
PATH_MAX_HEADING = np.radians(75.0)  # a sharp turn: past this heading the path is no longer drawn by distance ahead
LANE_LINE_MIN_PROB = 0.4   # a line this sure is drawn in full and holds the road wide enough for it


@dataclass
class SceneModel:
  """The model output the scene draws: each line as (x, y) samples, plus how far ahead to draw."""
  lane_lines: list = field(default_factory=list)      # 4 arrays (N, >=2): x forward, y right
  lane_line_probs: np.ndarray = field(default_factory=lambda: np.zeros(4, dtype=np.float32))
  road_edges: list = field(default_factory=list)      # 2 arrays: left, right
  path: np.ndarray = field(default_factory=lambda: np.empty((0, 3), dtype=np.float32))
  max_x: float = 150.0        # m of road drawn ahead
  edge_std: float = 0.0  # uncertainty in the road edges, for map blending
  path_max_x: float = 100.0   # m of path drawn ahead (the plan's length)
  has_both_edge_stds: bool = False  # only use lane support with a complete pair of reported edge uncertainties


@dataclass
class SceneLead:
  d_rel: float      # m ahead
  y_right: float    # m right of the device
  is_radar: bool
  secondary: bool = False
  track_id: int = 0  # Stable paint for neighbors, independent of distance order.


def line_y(line: np.ndarray, xs: np.ndarray) -> np.ndarray:
  """A model line's lateral offset at xs; held flat behind its first point and past its last."""
  return np.interp(xs, line[:, 0], line[:, 1]).astype(np.float32)


def forward_path(path: np.ndarray) -> np.ndarray:
  """The path up to where it stops heading forward.

  The road and path are drawn by distance ahead (one sideways offset per distance). In a sharp turn the path swings
  past 90 degrees and comes back toward you, and read that way it zigzags. So it ends where its heading first passes
  PATH_MAX_HEADING or its distance ahead stops growing. Its first two points are always kept (stopped, they can
  share one distance).
  """
  if path.shape[0] < 3:
    return path
  dx, dy = np.diff(path[:, 0]), np.diff(path[:, 1])
  turned = np.nonzero((dx <= 0) | (np.abs(np.arctan2(dy, dx)) > PATH_MAX_HEADING))[0]
  return path if len(turned) == 0 else path[:max(2, int(turned[0]) + 1)]


Edges = tuple[np.ndarray, np.ndarray]


def has_road_edges(model: SceneModel) -> bool:
  return len(model.road_edges) >= 2 and all(e.shape[0] >= 2 for e in model.road_edges[:2])


def edge_bounds(model: SceneModel, xs: np.ndarray) -> Edges | None:
  """The road's edges at xs as they are, for a model SceneSmoother has already widened and steadied."""
  if not has_road_edges(model):
    return None
  left, right = line_y(model.road_edges[0], xs), line_y(model.road_edges[1], xs)
  return (left, right) if np.all(right - left > 1.0) else None


def lane_center(lines: list, probs: np.ndarray, path: np.ndarray, xs: np.ndarray,
                bounds: Edges | None = None) -> np.ndarray:
  """Your lane's center at xs: midway between your lane's lines (sampled at xs) when both are seen; when they are
  not, midway across the road (bounds) or, with no road edges either, your path; a blend in between, so a line
  going unsure moves the center smoothly.

  Midway across the road rather than the path: the road is drawn as distances from this center, steadied, and in a
  turn the path changes shape faster than those distances follow, so the road would take the path's bends.
  """
  if bounds is not None:
    fallback = (bounds[0] + bounds[1]) / 2
  else:
    path = forward_path(path)
    fallback = line_y(path, xs) if path.shape[0] >= 2 else np.zeros_like(xs)
  if len(lines) < 3 or lines[1] is None or lines[2] is None:
    return fallback
  w = float(np.clip((min(probs[1], probs[2]) - CENTER_FROM_PROB) / (CENTER_FULL_PROB - CENTER_FROM_PROB), 0.0, 1.0))
  return w * (lines[1] + lines[2]) / 2 + (1.0 - w) * fallback
