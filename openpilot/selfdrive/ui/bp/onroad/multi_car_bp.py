"""Display-only neighbors from Ford Radar Leads. Never feed them back into lead selection."""
import math

import numpy as np

from openpilot.bluepilot.ui.radar_tracks import MAX_AGE_NS, MAX_SCAN_POINTS, _healthy
from openpilot.selfdrive.ui.bp.onroad.lead_readout_bp import JUMP_FRAC, JUMP_M
from openpilot.bluepilot.ui.scene_geometry import (
  LANE_LINE_MIN_PROB, MIN_LEAD_X, SceneLead, SceneModel, edge_bounds, forward_path, has_road_edges, lane_center, line_y,
)

MIN_EGO_SPEED = 1.0  # m/s, keep parking-speed noise from showing traffic
MAX_CARS = 4
CONFIRM_SCANS = 3
NEAR_RANGE_MARGIN = 1.5  # m of hysteresis for an already confirmed neighbor
LANE_TOLERANCE = .3  # m, only relax the lane margin for established tracks


def _on_neighboring_road(model: SceneModel, xs: np.ndarray, ys: np.ndarray, tolerance: float | np.ndarray) -> np.ndarray:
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
  return inside & (np.abs(ys - center) <= 8.5) & ((ys <= left + tolerance) | (ys >= right - tolerance))


class TrafficCars:
  def __init__(self):
    self._stamp = 0
    self._tracks: dict[int, tuple[int, float, float, int]] = {}
    self._confirmed: list[tuple[float, float, int, float, float]] = []

  def clear(self) -> None:
    self._tracks.clear()
    self._confirmed.clear()

  def update(self, stamp: int, scan, radar, speed: float, model: SceneModel, offset: float) -> list[SceneLead]:
    # Clear on a stop even between scans. Restart confirmation from scratch when moving again.
    if not math.isfinite(speed) or speed < MIN_EGO_SPEED or not has_road_edges(model) or not _healthy(scan):
      self._stamp = stamp
      self.clear()
      return []
    if stamp != self._stamp:
      self._confirm(stamp, scan, speed, model, offset)

    if not self._confirmed:
      return []

    # Test the drawn sprite and the actual detection together. A new model can arrive between scans.
    positions = np.asarray(self._confirmed)
    xs, ys = np.vstack((positions[:, :2], positions[:, 3:])).T
    xs[:len(positions)] = np.maximum(MIN_LEAD_X, xs[:len(positions)])
    visible = _on_neighboring_road(model, xs, ys, LANE_TOLERANCE).reshape(2, -1).all(axis=0)
    for (_, _, key, _, _), show in zip(self._confirmed, visible, strict=True):
      if not show:
        self._tracks.pop(key, None)
    # A lead can be selected between scans. Check both IDs and positions even when the scan hasn't changed.
    leads = [lead for lead in (radar.leadOne, radar.leadTwo) if lead.present]
    cars: list[SceneLead] = []
    for d, y, key, _, _ in self._confirmed:
      if key not in self._tracks:
        continue
      if any((lead.radar and key == lead.radarTrackId) or
             (abs(lead.dRel - d) < 3 and abs(lead.yRel + y - offset) < 1.5) for lead in leads):
        continue
      if any(abs(car.d_rel - d) < 5 and abs(car.y_right - y) < 1.5 for car in cars):
        continue
      cars.append(SceneLead(d, y, True, secondary=True, track_id=key))
      if len(cars) == MAX_CARS:
        break
    # Clamp for drawing after deduplication has used the smoothed ranges.
    for car in cars:
      car.d_rel = max(MIN_LEAD_X, car.d_rel)
    return cars

  def _confirm(self, stamp: int, scan, speed: float, model: SceneModel, offset: float) -> None:
    previous = self._tracks if 0 < stamp - self._stamp <= MAX_AGE_NS else {}
    self._stamp, self._tracks, self._confirmed = stamp, {}, []
    # Ford can publish a lone camera object until the radar orientation is known.
    if not 2 <= len(scan.points) <= MAX_SCAN_POINTS:
      return

    points = {}
    for point in scan.points:
      key, d, y = point.trackId, point.dRel, -point.yRel + offset
      old = previous.pop(key, None)
      count, old_d, old_y, last_seen = old or (0, d, y, stamp)
      if stamp - last_seen > MAX_AGE_NS or abs(d - old_d) > 6 or abs(y - old_y) > 1.5:
        count, old_d, old_y = 0, d, y
      min_range = MIN_LEAD_X - NEAR_RANGE_MARGIN if count >= CONFIRM_SCANS else MIN_LEAD_X
      if not (min_range <= d <= 100. and math.isfinite(y)):
        continue
      # Ford reports range rate in m/s. Only the component of ego speed along this ray closes on a fixed object.
      if not 2 < speed * d / math.hypot(d, point.yRel) + point.vRel < 70:
        continue
      points.setdefault(key, (d, y, count, old_d, old_y))

    # Remember only missing confirmed IDs. Never draw a missed return or extend its lifetime on a miss.
    for key, track in previous.items():
      if track[0] >= CONFIRM_SCANS and stamp - track[3] <= MAX_AGE_NS:
        self._tracks[key] = track
    if not points:
      return

    xs, ys, counts, _, _ = np.asarray(list(points.values())).T
    eligible = _on_neighboring_road(model, xs, ys, (counts >= CONFIRM_SCANS) * LANE_TOLERANCE)
    for (key, (d, y, count, old_d, old_y)), show in zip(points.items(), eligible, strict=True):
      if not show:
        continue
      raw_d, raw_y = d, y
      d, y = old_d + .6 * (d - old_d), old_y + .3 * (y - old_y)
      self._tracks[key] = count + 1, d, y, stamp
      if count + 1 >= CONFIRM_SCANS:
        self._confirmed.append((d, y, key, raw_d, raw_y))
    self._confirmed.sort()


class LeadSprites:
  """Visual history of the selected radar tracks, independent of the two lead readouts."""

  def __init__(self):
    self._stamp = 0
    self._positions: dict[int, tuple[float, float]] = {}

  def clear(self) -> None:
    self._positions.clear()

  def update(self, stamp: int, radar, slots: list[SceneLead | None], offset: float) -> list[SceneLead]:
    dt = (stamp - self._stamp) / 1e9
    previous = self._positions if 0 <= stamp - self._stamp <= MAX_AGE_NS else {}
    self._stamp, self._positions = stamp, {}
    cars = []
    for i, slot in enumerate(slots):
      if slot is None:
        continue
      lead = radar.leadOne if i == 0 else radar.leadTwo
      key = lead.radarTrackId
      if lead.radar and key >= 0:
        # The primary owns a shared ID. Smooth once per radar sample even if the UI redraws it.
        if key in self._positions:
          continue
        d, y = lead.dRel, -lead.yRel + offset
        old = previous.get(key)
        if old is not None and abs(d - old[0]) <= max(JUMP_M, JUMP_FRAC * old[0]):
          d = old[0] + dt / (.4 + dt) * (d - old[0])
          y = old[1] + dt / (.5 + dt) * (y - old[1])
        self._positions[key] = d, y
        slot = SceneLead(d, y, True, track_id=key)
      if i == 0 and 0 < slot.d_rel < MIN_LEAD_X:
        slot = SceneLead(MIN_LEAD_X, slot.y_right, slot.is_radar, track_id=slot.track_id)
      cars.append(slot)
    return cars
