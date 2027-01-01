import unittest
from types import SimpleNamespace as NS

import numpy as np

from openpilot.selfdrive.ui.bp.onroad.multi_car_bp import TrafficCars
from openpilot.bluepilot.ui.scene_geometry import SceneModel


def point(track, distance, right, speed=0.):
  return NS(trackId=track, dRel=distance, yRel=-right, vRel=speed)


class TestTrafficCars(unittest.TestCase):
  def setUp(self):
    self.cars = TrafficCars()
    self.model = SceneModel(path=np.array([[0., 0., 0.], [100., 0., 0.]]))
    self.model.road_edges = [np.array([[0., y], [100., y]]) for y in (-9., 9.)]
    self.scan = NS(points=[], errors=NS(canError=False, radarFault=False, wrongConfig=False, radarUnavailableTemporary=False))
    self.radar = NS(leadOne=NS(present=False), leadTwo=NS(present=False))

  def update(self, tick):
    return self.cars.update(tick * 50_000_000, self.scan, self.radar, 20., self.model, 0.)

  def test_only_four_nearest_persistent_moving_neighbors(self):
    self.scan.points = [point(i, i * 10., 3.6) for i in range(6, 0, -1)] + [point(7, 5., 0.), point(8, 6., -3., -20.)]
    self.assertEqual(self.update(1), [])
    for _ in range(4):
      self.assertEqual(self.update(1), [])
    self.update(2)
    cars = self.update(3)
    self.assertEqual([car.d_rel for car in cars], [10., 20., 30., 40.])
    self.assertTrue(all(car.secondary for car in cars))

  def test_ignore_both_leads_and_duplicate_returns_on_a_bend(self):
    self.model.path[-1, 1] = 10.
    self.radar.leadOne = NS(present=True, radar=True, radarTrackId=1, dRel=50., yRel=-1.)
    self.radar.leadTwo = NS(present=True, radar=False, dRel=50., yRel=-8.6)
    self.scan.points = [point(1, 50., 1.), point(2, 50., 8.7), point(3, 50., 5.),
                        point(4, 30., -1.), point(5, 31., -.9), point(4, 70., 11.)]
    for tick in range(1, 4):
      cars = self.update(tick)
    self.assertEqual([(c.d_rel, c.y_right) for c in cars], [(30., -1.)])

  def test_fault_and_long_gap_restart_confirmation(self):
    self.scan.points = [point(1, 30., -3.6), point(2, 40., 0.)]
    for tick in range(1, 4):
      self.update(tick)
    self.scan.errors.radarFault = True
    self.assertEqual(self.update(4), [])
    self.scan.errors.radarFault = False
    self.assertEqual(self.update(5), [])
    self.assertEqual(self.update(6), [])
    self.assertEqual(self.update(20), [])

  def test_lane_lines_take_priority_when_path_moves_toward_next_lane(self):
    self.model.path[:, 1] = 3.5
    self.model.lane_lines = [np.array([[0., y], [100., y]]) for y in (-5.4, -1.8, 1.8, 5.4)]
    self.model.lane_line_probs = np.ones(4)
    self.scan.points = [point(1, 30., 0.), point(2, 30., 3.6)]
    for tick in range(1, 4):
      cars = self.update(tick)
    self.assertEqual([c.y_right for c in cars], [3.6])

  def test_promotion_between_scans_removes_neighbor(self):
    self.scan.points = [point(1, 30., -3.6), point(2, 40., 0.)]
    for tick in range(1, 4):
      self.update(tick)
    self.radar.leadOne = NS(present=True, radar=True, radarTrackId=1, dRel=30., yRel=3.6)
    self.assertEqual(self.update(3), [])

  def test_fixed_roadside_object_has_only_radial_closing_speed(self):
    for tick, d in enumerate((14., 13., 12.), 1):
      self.scan.points = [point(1, d, 8., -20. * d / np.hypot(d, 8.)), point(2, 40., 0.)]
      self.assertEqual(self.update(tick), [])

  def test_stale_speed_or_leads_hide_neighbors_without_affecting_rings(self):
    from unittest.mock import patch
    from openpilot.selfdrive.ui.bp.onroad.radar_tracks_bp import fresh_scan
    services = ("modelV2", "radarTracks", "radarState", "carState")
    sm = NS(valid=dict.fromkeys(services, True), recv_time=dict.fromkeys(services, 100.), logMonoTime=dict.fromkeys(services, 1))
    state = NS(sm=sm, received_since_started=lambda _: True)
    with patch("time.monotonic", return_value=100.1):
      self.assertTrue(fresh_scan(state, traffic=True))
      for service in ("carState", "radarState"):
        sm.recv_time[service] = 99.
        self.assertFalse(fresh_scan(state, traffic=True))
        self.assertTrue(fresh_scan(state))
        sm.recv_time[service] = 100.

  def test_stopping_clears_confirmed_neighbors_even_between_scans(self):
    self.scan.points = [point(1, 30., 3.6, 8.), point(2, 40., 0.)]
    for tick in range(1, 4):
      cars = self.update(tick)
    self.assertEqual(len(cars), 1)
    for speed in (0., .3, .9):
      self.assertEqual(self.cars.update(150_000_000, self.scan, self.radar, speed, self.model, 0.), [])
    self.assertEqual(self.update(4), [])
    self.assertEqual(self.update(5), [])
    self.assertEqual(len(self.update(6)), 1)

  def test_use_edges_at_track_distance_and_leave_room_for_the_sprite(self):
    self.model.road_edges = [np.array([[0., -6.], [100., -2.]]), np.array([[0., 2.], [100., 6.]])]
    self.scan.points = [point(1, 10., -3.6), point(2, 10., 3.6), point(3, 80., -3.6), point(4, 80., 3.6), point(5, 60., 4.)]
    for tick in range(1, 4):
      cars = self.update(tick)
    self.assertEqual([(c.d_rel, c.y_right) for c in cars], [(10., -3.6), (80., 3.6)])

  def test_no_road_evidence_no_sprites(self):
    self.model.road_edges = []
    self.scan.points = [point(1, 30., 3.6), point(2, 40., 0.)]
    for tick in range(1, 4):
      self.assertEqual(self.update(tick), [])

  def test_single_camera_fallback_track_is_not_evidence_of_radar_traffic(self):
    self.scan.points = [point(1, 30., 3.6)]
    for tick in range(1, 5):
      self.assertEqual(self.update(tick), [])

  def test_widening_lane_clears_a_car_before_next_radar_scan(self):
    self.model.lane_lines = [np.array([[0., y], [100., y]]) for y in (-6., -1.8, 1.8, 6.)]
    self.model.lane_line_probs = np.ones(4)
    self.scan.points = [point(1, 30., 2.6), point(2, 40., 0.)]
    for tick in range(1, 4):
      cars = self.update(tick)
    self.assertEqual(len(cars), 1)
    self.model.lane_lines[2][:, 1] = 3.
    self.assertEqual(self.update(3), [])
    self.assertEqual(self.update(4), [])

  def establish(self):
    self.scan.points = [point(1, 30., 2.5), point(2, 40., 0.), point(3, 50., 0.)]
    self.assertEqual(self.update(1), [])
    self.assertEqual(self.update(2), [])
    self.assertEqual(len(self.update(3)), 1)

  def test_lane_margin_only_relaxes_for_established_vehicles(self):
    self.establish()
    self.scan.points = [point(1, 30., 2.2), point(2, 40., -2.2)]
    for tick in range(4, 9):
      self.assertEqual([c.d_rel for c in self.update(tick)], [30.])
    self.scan.points[0] = point(1, 30., 1.9)
    self.assertEqual(self.update(9), [])

  def test_missing_track_is_hidden_but_can_return_within_250_ms(self):
    self.establish()
    car = self.scan.points.pop(0)
    for tick in range(4, 8):
      self.assertEqual(self.update(tick), [])
    self.scan.points.append(car)
    self.assertEqual(len(self.update(8)), 1)
    self.scan.points.pop()
    for tick in range(9, 14):
      self.assertEqual(self.update(tick), [])
    self.scan.points.append(car)
    self.assertEqual(self.update(14), [])
    self.assertEqual(self.update(15), [])
    self.assertEqual(len(self.update(16)), 1)

  def test_confirmed_neighbor_stays_visible_across_near_range_jitter(self):
    self.scan.points = [point(1, 4.5, -3.6), point(2, 3.8, 3.6)]
    for tick in range(1, 4):
      cars = self.update(tick)
    self.assertEqual([c.track_id for c in cars], [1])
    for tick, distance in enumerate((3.9, 2.9, 4.1, 3.7, 4.3), 4):
      self.scan.points[0] = point(1, distance, -3.6)
      cars = self.update(tick)
      self.assertEqual([c.track_id for c in cars], [1])
      self.assertGreaterEqual(cars[0].d_rel, 4.)
    self.scan.points[0] = point(1, 2.4, -3.6)
    self.assertEqual(self.update(9), [])
    self.scan.points[0] = point(1, 4.3, -3.6)
    self.assertEqual(self.update(10), [])

  def test_expired_near_neighbor_must_confirm_again_at_full_range(self):
    self.scan.points = [point(1, 4.5, -3.6), point(2, 30., 0.), point(3, 40., 0.)]
    for tick in range(1, 4):
      cars = self.update(tick)
    self.assertEqual([c.track_id for c in cars], [1])
    self.scan.points.pop(0)
    for tick in range(4, 9):
      self.assertEqual(self.update(tick), [])
    self.scan.points.append(point(1, 3.9, -3.6))
    self.assertEqual(self.update(9), [])
    self.scan.points[-1] = point(1, 4.3, -3.6)
    self.assertEqual(self.update(10), [])
    self.assertEqual(self.update(11), [])
    self.assertEqual([c.track_id for c in self.update(12)], [1])

  def test_new_track_needs_consecutive_scans(self):
    self.scan.points = [point(1, 30., 2.5), point(2, 40., 0.), point(3, 50., 0.)]
    self.update(1)
    self.update(2)
    car = self.scan.points.pop(0)
    self.update(3)
    self.scan.points.append(car)
    self.assertEqual(self.update(4), [])
    self.assertEqual(self.update(5), [])
    self.assertEqual(len(self.update(6)), 1)

  def test_road_exit_cancels_history_even_before_smoothing(self):
    self.establish()
    self.model.road_edges[1][:, 1] = 3.6
    self.scan.points[0] = point(1, 30., 2.7)
    self.assertEqual(self.update(4), [])
    self.model.road_edges[1][:, 1] = 9.
    self.assertEqual(self.update(5), [])

  def test_latest_detection_must_still_fit_between_scans(self):
    self.establish()
    self.scan.points[0] = point(1, 30., 2.7)
    self.assertEqual(len(self.update(4)), 1)
    self.model.road_edges[1][:, 1] = 3.6
    self.assertEqual(self.update(4), [])
    self.model.road_edges[1][:, 1] = 9.
    self.assertEqual(self.update(4), [])
    self.assertEqual(self.update(5), [])

  def test_neighbor_identity_follows_the_track_when_distance_order_changes(self):
    self.scan.points = [point(17, 30., -3.6), point(24, 31., 3.6)]
    for tick in range(1, 4):
      cars = self.update(tick)
    self.assertEqual([car.track_id for car in cars], [17, 24])
    self.scan.points = [point(24, 29., 3.6), point(17, 32., -3.6)]
    self.assertEqual([car.track_id for car in self.update(4)], [24, 17])


class TestLeadSprites(unittest.TestCase):
  def setUp(self):
    from openpilot.selfdrive.ui.bp.onroad.multi_car_bp import LeadSprites
    self.sprites = LeadSprites()

  @staticmethod
  def lead(key, distance, right=0.):
    return NS(radarTrackId=key, radar=True, dRel=distance, yRel=-right)

  def update(self, tick, first, second=None):
    from openpilot.selfdrive.ui.bp.onroad.rendered_world import SceneLead
    slots = [SceneLead(ld.dRel, -ld.yRel, ld.radar) if ld else None for ld in (first, second)]
    return self.sprites.update(tick * 50_000_000, NS(leadOne=first, leadTwo=second), slots, 0.)

  def test_primary_wins_when_two_slots_report_one_radar_track(self):
    self.update(1, self.lead(0, 6), self.lead(2, 12))
    cars = self.update(2, self.lead(0, 9), self.lead(0, 9))
    self.assertEqual(len(cars), 1)
    self.assertLess(cars[0].d_rel, 9)

  def test_only_the_primary_is_pinned_and_its_measurement_is_unchanged(self):
    primary = self.lead(1, 2.5)
    cars = self.update(1, primary, self.lead(2, 3.))
    self.assertEqual([car.d_rel for car in cars], [4., 3.])
    self.assertEqual(primary.dRel, 2.5)
    self.assertLess(self.update(2, self.lead(1, 5.))[0].d_rel, 4.1)

  def test_position_follows_id_across_slots_and_expires(self):
    self.update(1, self.lead(1, 12., 1.), self.lead(2, 10., -1.))
    a, b = self.update(2, self.lead(2, 11.), self.lead(1, 11.))
    self.assertLess(a.d_rel, b.d_rel)
    self.assertLess(a.y_right, 0.)
    self.assertGreater(b.y_right, 0.)
    self.assertEqual(self.update(2, self.lead(2, 11.))[0], a)
    self.assertEqual(self.update(9, self.lead(2, 12.))[0].d_rel, 12.)
    self.sprites.clear()
    self.assertEqual(self.update(10, self.lead(2, 13.))[0].d_rel, 13.)

  def test_unknown_ids_and_vision_are_never_merged(self):
    for radar in (False, True):
      lead = self.lead(-1, 10.)
      lead.radar = radar
      self.assertEqual(len(self.update(1, lead, lead)), 2)
