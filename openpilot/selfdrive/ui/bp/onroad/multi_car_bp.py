"""Display-only neighbors from Ford Radar Leads. Never feed them back into lead selection."""
import math

import numpy as np

from openpilot.bluepilot.ui.radar_tracks import MAX_AGE_NS, MAX_SCAN_POINTS, _healthy
from openpilot.selfdrive.ui.bp.onroad.rendered_world import (
  LANE_LINE_MIN_PROB, SceneLead, SceneModel, edge_bounds, forward_path, has_road_edges, lane_center, line_y,
)

MIN_EGO_SPEED = 1.0  # m/s, keep parking-speed noise from showing traffic
MAX_CARS = 4
CONFIRM_SCANS = 3


def _on_neighboring_road(model: SceneModel, xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
  """Check positions in meters forward and right against the model at their actual range."""
  path = forward_path(model.path)
  bounds = edge_bounds(model, xs)
  if bounds is None or len(path) < 2:
    return np.zeros(len(xs), dtype=bool)

  # Leave room for the vehicle body and don't extrapolate past the last road sample.
  limit = min(100., path[-1, 0], *(edge[-1, 0] for edge in model.road_edges[:2]), model.max_x)
  inside = (xs <= limit) & (bounds[0] + 1. <= ys) & (ys <= bounds[1] - 1.)
  lines = [line_y(line, xs) if len(line) >= 2 else None for line in model.lane_lines[:3]]
  center = lane_center(lines, model.lane_line_probs, path, xs)
  # Use the path where markings disappear. A confident marking also excludes cars inside a widening lane.
  left, right = center - 2.4, center + 2.4
  if len(lines) >= 3:
    if lines[1] is not None and model.lane_line_probs[1] >= LANE_LINE_MIN_PROB:
      left = np.minimum(left, lines[1] - .5)
    if lines[2] is not None and model.lane_line_probs[2] >= LANE_LINE_MIN_PROB:
      right = np.maximum(right, lines[2] + .5)
  return inside & (np.abs(ys - center) <= 8.5) & ((ys <= left) | (ys >= right))


class TrafficCars:
  def __init__(self):
    self._stamp = 0
    self._tracks: dict[int, tuple[int, float, float]] = {}
    self._confirmed: list[tuple[float, float, int]] = []

  def update(self, stamp: int, scan, radar, speed: float, model: SceneModel, offset: float) -> list[SceneLead]:
    # Clear on a stop even between scans. Restart confirmation from scratch when moving again.
    if not math.isfinite(speed) or speed < MIN_EGO_SPEED or not has_road_edges(model):
      self._stamp = stamp
      self._tracks.clear()
      self._confirmed.clear()
      return []
    if stamp != self._stamp:
      self._confirm(stamp, scan, speed, model, offset)

    if not self._confirmed:
      return []

    # Check smoothed positions against the latest model, including frames between scans.
    xs, ys, _ = np.asarray(self._confirmed).T
    visible = _on_neighboring_road(model, xs, ys)
    # A lead can be selected between scans. Check both IDs and positions even when the scan hasn't changed.
    leads = [lead for lead in (radar.leadOne, radar.leadTwo) if lead.present]
    cars: list[SceneLead] = []
    for (d, y, key), show in zip(self._confirmed, visible, strict=True):
      if not show:
        continue
      if any((lead.radar and key == lead.radarTrackId) or
             (abs(lead.dRel - d) < 3 and abs(lead.yRel + y - offset) < 1.5) for lead in leads):
        continue
      if any(abs(car.d_rel - d) < 5 and abs(car.y_right - y) < 1.5 for car in cars):
        continue
      cars.append(SceneLead(d, y, True, secondary=True))
      if len(cars) == MAX_CARS:
        break
    return cars

  def _confirm(self, stamp: int, scan, speed: float, model: SceneModel, offset: float) -> None:
    previous = self._tracks if 0 < stamp - self._stamp <= MAX_AGE_NS else {}
    self._stamp, self._tracks, self._confirmed = stamp, {}, []
    # Ford can publish a lone camera object until the radar orientation is known.
    if not _healthy(scan) or not 2 <= len(scan.points) <= MAX_SCAN_POINTS:
      return

    points = {}
    for point in scan.points:
      key, d, y = point.trackId, point.dRel, -point.yRel + offset
      if not (4 <= d <= 100. and math.isfinite(y)):
        continue
      # Ford reports range rate in m/s. Only the component of ego speed along this ray closes on a fixed object.
      if not 2 < speed * d / math.hypot(d, point.yRel) + point.vRel < 70:
        continue
      points.setdefault(key, (d, y))
    if not points:
      return

    xs, ys = np.asarray(list(points.values())).T
    for (key, (d, y)), eligible in zip(points.items(), _on_neighboring_road(model, xs, ys), strict=True):
      if not eligible:
        continue
      count, old_d, old_y = previous.get(key, (0, d, y))
      if abs(d - old_d) > 6 or abs(y - old_y) > 1.5:
        count, old_d, old_y = 0, d, y
      d, y = old_d + .6 * (d - old_d), old_y + .3 * (y - old_y)
      self._tracks[key] = count + 1, d, y
      if count + 1 >= CONFIRM_SCANS:
        self._confirmed.append((d, y, key))
    self._confirmed.sort()
