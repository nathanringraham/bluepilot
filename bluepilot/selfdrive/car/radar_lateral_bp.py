# ---- plain-English guide ----
# Offline proposal. During a Ford stop, an adjacent return can win when the factory camera
# no longer backs the centered track. Check the winner against the model before fusion.
# The independent low-speed obstacle override still sees every published track.
# ---------------------------------
from opendbc.sunnypilot.car.ford.bluepilot.radar_canfd import uses_canfd_radar


def reject_adjacent_match(CP, CP_SP, v_ego, lead, track, camera_offset):
  # Match the creep-speed region (m/s) only on a drive using Ford Radar Leads.
  if CP.brand != "ford" or not uses_canfd_radar(CP, CP_SP) or not abs(v_ego) < 4.0:
    return False

  # Limit this experiment to a confident, close vision lead (m from the radar).
  if not (lead.prob >= .9 and .75 < lead.x[0] - camera_offset < 25.0):
    return False

  # Radar measures left positive and vision right positive. Allow at least 1 m
  # or three times the model's lateral uncertainty (m), whichever is larger.
  uncertainty = lead.yStd[0]
  return uncertainty >= 0 and abs(track.yRel + lead.y[0]) > max(1.0, 3.0 * uncertainty)
