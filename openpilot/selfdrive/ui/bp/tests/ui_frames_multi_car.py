"""3X Driving View settings checks, run inside the UI frame harness."""


def check_radar_settings(layout, settings, draw, attempt):
  import time
  from unittest.mock import patch

  from openpilot.common.params import Params
  from openpilot.selfdrive.ui.layouts.main import PanelType

  from openpilot.system.ui.lib.application import gui_app, MouseEvent, MousePos

  def multiple_car_icons():
    params = Params()
    old = {key: params.get(key) for key in ("BPHideCameraView", "BPDrivingScene", "FordPrefCanFdRadarLeads", "BPMultiCarIcons")}
    try:
      layout.open_settings(PanelType["BLUEPILOT"])
      page = settings._panels[PanelType["BLUEPILOT"]].instance
      rows = page._scroller._items
      assert rows[rows.index(page._scene_lead_vehicle) + 1] is page._multi_car_icons
      assert not params.get_default_value("BPMultiCarIcons")
      params.put_bool("BPMultiCarIcons", True, block=True)
      for minimal, scene, radar in ((False, 1, True), (True, 0, True), (True, 1, False), (True, 1, True)):
        params.put_bool("FordPrefCanFdRadarLeads", radar, block=True)
        params.put_bool("BPHideCameraView", minimal, block=True)
        with patch("openpilot.selfdrive.ui.bp.layouts.settings.bluepilot.canfd_radar_supported", return_value=True):
          page._set_driving_scene(scene)
        assert params.get_bool("BPMultiCarIcons")
        assert page._canfd_radar_leads.action_item.get_state() == radar
        assert page._multi_car_icons.action_item.enabled == (minimal and scene == 1 and radar)
      with patch("openpilot.selfdrive.ui.bp.layouts.settings.bluepilot.canfd_radar_supported", return_value=False):
        page._update_toggles()
        assert not page._multi_car_icons.action_item.enabled
    finally:
      for key, value in old.items():
        if value is None:
          params.remove(key)
        else:
          params.put(key, value, block=True)
      layout.open_settings(PanelType.DEVICE)

  attempt("settings/BLUEPILOT/Multiple Lead Car Icons only in Rendered", multiple_car_icons)

  def radar_overlay_size_persists():
    params = Params()
    size_key, enabled_key = "FordPrefRadarOverlaySize", "FordPrefShowRadarLeadOverlay"
    previous_size, previous_enabled = params.get(size_key), params.get(enabled_key)
    try:
      params.put(size_key, 1, block=True)
      params.put_bool(enabled_key, True, block=True)
      layout.open_settings(PanelType["BLUEPILOT"])
      page = settings._panels[PanelType["BLUEPILOT"]].instance
      selector = page._radar_overlay_size_btn.action_item
      draw(selector, 1)
      pos = MousePos(selector.rect.x + selector.button_width / 2, selector.rect.y + selector.rect.height / 2)
      now = time.monotonic()
      gui_app.mouse_events.extend([
        MouseEvent(pos, 0, True, False, True, now),
        MouseEvent(pos, 0, False, True, False, now),
      ])
      try:
        draw(selector, 1)
      finally:
        gui_app.mouse_events.clear()
      assert selector.selected_button == 0, "tapping Small did not select it"
      deadline = time.monotonic() + 1
      while params.get(size_key) != 0:
        assert time.monotonic() < deadline, "Small was not saved"
        time.sleep(0.01)
      layout.open_settings(PanelType.DEVICE)
      layout.open_settings(PanelType["BLUEPILOT"])
      assert selector.selected_button == 0, f"reopening showed size index {selector.selected_button}, expected Small (0)"
    finally:
      for key, previous in ((size_key, previous_size), (enabled_key, previous_enabled)):
        if previous is None:
          params.remove(key)
        else:
          params.put(key, previous, block=True)
      layout.open_settings(PanelType.DEVICE)

  attempt("settings/BLUEPILOT/Small radar overlay size survives reopening", radar_overlay_size_persists)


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
              "FordPrefShowRadarLeadOverlay": True,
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
      distances = []
      original = RenderedWorld.draw_lead_vehicle

      def record(world, cam, lead, pal):
        sprites.append(lead.secondary)
        if not lead.secondary:
          distances.append(lead.d_rel)
        original(world, cam, lead, pal)

      def frame():
        sprites.clear()
        distances.clear()
        for name in ("modelV2", "radarTracks", "radarState"):
          messages[name].logMonoTime += 50_000_000
        send_frame()

      with patch.object(RenderedWorld, "draw_lead_vehicle", record):
        draw(view, 8, frame)
        assert True in sprites, "no neighboring car drawn in moving traffic"
        with patch("openpilot.selfdrive.ui.bp.onroad.model_renderer_bp.fresh_scan", return_value=False):
          draw(view, 1, frame)
          assert True not in sprites
        draw(view, 1, frame)
        assert True not in sprites, "stale confirmation survived invalid radar"
        draw(view, 2, frame)
        assert True in sprites
        messages["carState"].carState.standstill = True
        draw(view, 1, frame)
        assert sprites == [False], f"expected only the primary lead when stopped, got {sprites}"
        radar = messages["radarState"].radarState
        for lead in (radar.leadOne, radar.leadTwo):
          lead.radarTrackId, lead.dRel = 7, 2.5
        draw(view, 1, frame)
        assert distances == [4.] and radar.leadOne.dRel == 2.5
        assert view.model_renderer.chevron_metrics.tag_boxes[0] is not None, "missing tag on pinned primary"
        messages["carState"].carState.standstill = False
        draw(view, 1, frame)
        assert distances == [4.], "duplicate lead on resume"
        view.hide_event()

        params.put_bool("BPMultiCarIcons", False, block=True)
        ui_state.update_params()
        view = view_cls()
        view.show_event()
        draw(view, 2, frame)
        assert distances == [2.5, 2.5], "toggle off must pass both original distances to the renderer"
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
