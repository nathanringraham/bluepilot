"""3X Driving View settings checks, run inside the UI frame harness."""


def check_multi_car(layout, settings, attempt):
  from openpilot.common.params import Params
  from openpilot.selfdrive.ui.layouts.main import PanelType

  def multiple_car_icons():
    params = Params()
    old = {key: params.get(key) for key in ("BPHideCameraView", "BPDrivingScene")}
    try:
      layout.open_settings(PanelType["BLUEPILOT"])
      page = settings._panels[PanelType["BLUEPILOT"]].instance
      rows = page._scroller._items
      assert rows[rows.index(page._scene_lead_vehicle) + 1] is page._multi_car_icons
      assert not params.get_default_value("BPMultiCarIcons")
      for minimal, scene in ((False, 1), (True, 0), (True, 1)):
        params.put_bool("BPHideCameraView", minimal, block=True)
        page._set_driving_scene(scene)
        assert page._multi_car_icons.action_item.enabled == (minimal and scene == 1)
    finally:
      for key, value in old.items():
        if value is None:
          params.remove(key)
        else:
          params.put(key, value, block=True)
      layout.open_settings(PanelType.DEVICE)

  attempt("settings/BLUEPILOT/Multiple Lead Car Icons only in Rendered", multiple_car_icons)


def check_traffic(view_cls, build_messages, feed, draw, attempt, send_frame, reset_theme_caches):
  from unittest.mock import patch

  from opendbc.car.ford.values import FordFlags
  from opendbc.sunnypilot.car.ford.bluepilot.radar_canfd import FORD_SP_FLAG_CANFD_RADAR
  from openpilot.cereal import custom
  from openpilot.common.params import Params
  from openpilot.selfdrive.ui.bp.onroad.rendered_world import RenderedWorld
  from openpilot.selfdrive.ui.ui_state import ui_state

  def traffic():
    params = Params()
    messages = build_messages({"tracks": True})
    cp = messages["carParams"].carParams
    cp.flags = int(FordFlags.CANFD)
    sp = custom.CarParamsSP.new_message(flags=FORD_SP_FLAG_CANFD_RADAR)
    values = {"BPHideCameraView": True, "BPDrivingScene": 1, "BPMultiCarIcons": True, "BPSceneLeadVehicle": True,
              "BPThemePack": "", "BPThemeAutoSeasonal": False, "CarParamsPersistent": cp.as_reader().as_builder().to_bytes(),
              "CarParamsSPPersistent": sp.to_bytes()}
    previous = {key: params.get(key) for key in values}
    feed(messages)
    try:
      for key, value in values.items():
        params.put(key, value, block=True)
      reset_theme_caches()
      ui_state.update_params()
      view = view_cls()
      view.show_event()
      sprites = []
      original = RenderedWorld.draw_lead_vehicle

      def record(world, cam, lead, pal):
        sprites.append(lead.secondary)
        original(world, cam, lead, pal)

      def frame():
        sprites.clear()
        for name in ("modelV2", "radarTracks"):
          messages[name].logMonoTime += 50_000_000
        send_frame()

      with patch.object(RenderedWorld, "draw_lead_vehicle", record):
        draw(view, 8, frame)
        assert True in sprites, "no neighboring car drawn in moving traffic"
        messages["carState"].carState.standstill = True
        draw(view, 1, frame)
        assert sprites == [False], f"expected only the primary lead when stopped, got {sprites}"
      view.hide_event()
    finally:
      for key, value in previous.items():
        if value is None:
          params.remove(key)
        else:
          params.put(key, value, block=True)
      reset_theme_caches()
      ui_state.update_params()

  attempt("onroad/moving neighbors and stopped primary", traffic)
