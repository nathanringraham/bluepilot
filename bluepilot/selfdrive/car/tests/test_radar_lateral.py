import unittest
from types import SimpleNamespace

from opendbc.car.ford.values import FordFlags
from opendbc.sunnypilot.car.ford.bluepilot.radar_canfd import FORD_SP_FLAG_CANFD_RADAR
from openpilot.selfdrive.controls.radard import KalmanParams, Track, get_lead


class TestRadarLateral(unittest.TestCase):
  def select(self, offset=3.15, speed=0., prob=.99, active=True, primary=True, brand="ford", vision_y=.05, std=.24, obstacle=False, distance=3.25):
    cp = SimpleNamespace(brand=brand, flags=FordFlags.CANFD)
    sp = SimpleNamespace(flags=FORD_SP_FLAG_CANFD_RADAR if active else 0)
    lead = SimpleNamespace(x=[distance + 1.52], y=[vision_y], v=[0.], a=[0.], xStd=[1.], yStd=[std], vStd=[1.], prob=prob)
    track = Track(1, 0., KalmanParams(.05))
    track.update(distance + 2.55, offset, -speed, 0.)
    tracks = {1: track}
    if obstacle:
      # A closer centered return loses the velocity match but still qualifies for the independent override.
      tracks[2] = Track(2, 20., KalmanParams(.05))
      tracks[2].update(2., .2, 20., 20.)
    return get_lead(speed, True, tracks, lead, speed, prob, cp, sp, low_speed_override=primary)

  def test_adjacent_winner_falls_back_to_vision(self):
    result = self.select()
    self.assertFalse(result["radar"])
    self.assertAlmostEqual(result["yRel"], -.05)
    self.assertAlmostEqual(result["dRel"], 3.25)

  def test_scope_and_uncertainty(self):
    for options in ({"speed": 4.}, {"prob": .89}, {"active": False}, {"primary": False}, {"brand": "toyota"},
                    {"std": 1.2}, {"offset": 1., "vision_y": 0.}, {"offset": 3., "vision_y": -3.}):
      with self.subTest(options=options):
        self.assertTrue(self.select(**options)["radar"])

  def test_independent_obstacle_override(self):
    self.assertTrue(self.select(offset=.2, prob=.3)["radar"])

  def test_standstill_speed_noise(self):
    self.assertFalse(self.select(speed=-.002)["radar"])


  def test_override_after_rejection(self):
    self.assertEqual(self.select(obstacle=True)["radarTrackId"], 2)

  def test_vision_range(self):
    for distance in (.75, 25.):
      self.assertTrue(self.select(distance=distance)["radar"])
    for distance in (.76, 24.99):
      self.assertFalse(self.select(distance=distance)["radar"])
