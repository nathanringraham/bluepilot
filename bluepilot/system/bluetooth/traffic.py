"""Optional display sprites for BP View. Keep selected leads and diagnostic radar points unchanged."""
import math

import numpy as np

from openpilot.bluepilot.ui.scene_geometry import SceneLead, SceneModel
from openpilot.selfdrive.ui.bp.onroad.multi_car_bp import MAX_CARS, MIN_EGO_SPEED, LeadSprites, TrafficCars


def active_ford_radar(params):
  """Use this ignition cycle's configuration, never a persistent preference for the next start."""
  raw, extra = params.get("CarParams"), params.get("CarParamsSP")
  if not raw or not extra:
    return False
  from opendbc.car.structs import car
  from openpilot.cereal import custom
  from opendbc.sunnypilot.car.ford.bluepilot.radar_canfd import uses_canfd_radar
  with car.CarParams.from_bytes(raw) as cp, custom.CarParamsSP.from_bytes(extra) as sp:
    return cp.brand == "ford" and uses_canfd_radar(cp, sp)


def _line(line):
  if len(line.x) != len(line.y) or len(line.x) > 100:
    return np.empty((0, 2))
  points = np.column_stack((line.x, line.y))
  return points if np.isfinite(points).all() else np.empty((0, 2))


def _scene(model):
  lines = [_line(line) for line in model.laneLines] if len(model.laneLines) == len(model.laneLineProbs) == 4 else []
  return SceneModel(lane_lines=lines, lane_line_probs=np.asarray(list(model.laneLineProbs)) if lines else np.zeros(4),
                    road_edges=[_line(edge) for edge in model.roadEdges] if len(model.roadEdges) == 2 else [], path=_line(model.position))


def _sprite(car, role):
  return {"distanceM": round(car.d_rel, 3), "offsetM": round(car.y_right, 3), "trackId": car.track_id, "role": role}


class Traffic:
  def __init__(self):
    self.neighbors = TrafficCars()
    self.leads = LeadSprites()

  def update(self, msgs, scan_ns, radar_ns):
    radar, car = msgs["radarState"], msgs["carState"]
    speed = car.vEgo if not car.standstill and math.isfinite(car.vEgo) else 0.
    slots = []
    roles = []
    for index, lead in enumerate((radar.leadOne, radar.leadTwo)):
      if index and speed < MIN_EGO_SPEED:
        break
      if not lead.present or not 0 < lead.dRel <= 250 or not math.isfinite(lead.yRel):
        slots.append(None)
        continue
      if index and slots[0] and abs(lead.dRel - slots[0].d_rel) <= 3:
        break
      slots.append(SceneLead(lead.dRel, -lead.yRel, lead.radar, track_id=lead.radarTrackId if lead.radar else -1))
      roles.append("secondary" if index else "primary")
    # The phone draws in model coordinates. No device camera correction is needed.
    leads = self.leads.update(radar_ns, radar, slots, 0.)
    cars = [_sprite(lead, role) for lead, role in zip(leads, roles, strict=False)]
    neighbors = self.neighbors.update(scan_ns, msgs["radarTracks"], radar, speed, _scene(msgs["modelV2"]), 0.)
    for neighbor in neighbors:
      if neighbor.track_id >= 0 and not any(abs(lead.d_rel - neighbor.d_rel) < 3 and abs(lead.y_right - neighbor.y_right) < 1.5 for lead in leads):
        cars.append(_sprite(neighbor, "neighbor"))
    return cars[:MAX_CARS]
