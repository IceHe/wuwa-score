from dataclasses import replace
import queue
import threading
import unittest
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw, ImageEnhance

from wuwa_score.scanner import ANALYZING_ECHO, GpuStatus, PARTIAL_ECHO, scan_live
from wuwa_score.capture import GameWindow
from wuwa_score.ocr import comparison_icons_visible, echo_panel_changed, echo_panel_signature, material_preview
from wuwa_score.recognition import Echo, StatAnchor, StatRow


GAME = GameWindow(1, (0, 0, 1600, 900))


def sample(value, *, card=None):
    image = Image.new("RGB", (1600, 900), "#202838")
    outline = ImageDraw.Draw(image)
    x = 1490 + value
    outline.rectangle((x, 199, x + 5, 212), fill="#eee5d9")
    if card is not None:
        outline.rectangle((card, 130, card + 100, 254), outline="#f4dd8a", width=4)
    echo = Echo(
        3, (StatRow("攻击%", value, str(value)), StatRow("攻击", 100, "100")), (),
        anchors=(StatAnchor(0.8, 0.23), StatAnchor(0.8, 0.265)),
    )
    return image, echo


class TestLiveEcho(unittest.TestCase):
    def test_equipped_slot_change_without_inventory_border(self):
        from wuwa_score.ocr import echo_identity_changed

        signatures = []
        for slot, center in enumerate((206, 345, 435, 525, 615)):
            image, echo = sample(10)
            radius = 46 if slot == 0 else 35
            ImageDraw.Draw(image).ellipse((92 - radius, center - radius, 92 + radius, center + radius),
                                          outline="#f5ea9c", width=3)
            for size in ((1600, 900), (1280, 720), (1920, 1080)):
                signature = echo_panel_signature(image.resize(size), echo)
                self.assertEqual(signature.slot, slot)
                self.assertIsNone(signature.card)
            signatures.append(signature)
        for before, after in zip(signatures, signatures[1:]):
            self.assertTrue(echo_identity_changed(before, after))
            self.assertFalse(echo_identity_changed(before, replace(before, slot=None)))

    def test_rereads_when_equipped_ring_appears_after_stats(self):
        first, echo = sample(10)
        selected = first.copy()
        ImageDraw.Draw(selected).ellipse((46, 160, 138, 252), outline="#f5ea9c", width=3)
        frames = [first, first, first, selected, selected, selected]
        updates = queue.SimpleQueue()
        reader = Mock(equipped_names=(), roster_seen=False)
        reader.read.side_effect = lambda image, **kw: echo if image is first else replace(echo, equipped_slot=0)
        with patch("wuwa_score.ocr.EchoReader", return_value=reader):
            scan_live(updates, Mock(is_set=lambda: not frames), capture=lambda: (frames.pop(0), GAME))
        slots = []
        while not updates.empty():
            event = updates.get_nowait()
            if event.echo:
                slots.append(event.echo.equipped_slot)
        self.assertEqual(slots, [None, 0])

    def test_slot_watch_ignores_stale_capture_and_invalidates_once(self):
        from itertools import count
        from wuwa_score.scanner import SlotWatch

        updates = queue.SimpleQueue()
        watch = SlotWatch(updates, count(1))
        old = (GAME, 0)
        watch.target = current = (GAME, 1)
        watch.observe(old, 2)
        watch.observe(current, None)
        watch.observe(current, 1)
        self.assertTrue(updates.empty())
        watch.observe(current, 2)
        watch.observe(current, 3)
        self.assertTrue(watch.changed.is_set())
        clear = updates.get_nowait()
        self.assertTrue(clear.clear and clear.analyzing)
        self.assertTrue(updates.empty())


    def test_switch_during_read_cannot_republish_previous_score(self):
        from itertools import count
        from wuwa_score.scanner import SlotWatch, _scan_session

        first, old = sample(10)
        second, new = sample(40)
        ImageDraw.Draw(first).ellipse((46, 160, 138, 252), outline="#f5ea9c", width=3)
        ImageDraw.Draw(second).ellipse((57, 310, 127, 380), outline="#f5ea9c", width=3)
        changed = first.copy()
        ImageDraw.Draw(changed).rectangle((1450, 199, 1460, 212), fill="white")
        frames = [first, first, first, changed, second, second]
        updates = queue.SimpleQueue()
        sequence = count(1)
        watch = SlotWatch(updates, sequence)
        reader = Mock(equipped_names=())
        def read(image, **kwargs):
            if image is changed:
                watch.observe(watch.target, 1)
                return old
            return old if image is first else new

        reader.read.side_effect = read

        def capture():
            return frames.pop(0), GAME

        with patch("wuwa_score.ocr.EchoReader", return_value=reader):
            _scan_session(updates, Mock(is_set=lambda: not frames), capture, None, sequence, watch)
        events = []
        while not updates.empty():
            events.append(updates.get_nowait())
        self.assertEqual([event.echo for event in events], [None, old, None, new])
        self.assertTrue(events[2].clear)

    def test_retry_delay_resets_after_a_long_running_session(self):
        stop = Mock()
        stop.is_set.side_effect = [False, False, False, True]
        with (patch("wuwa_score.scanner._scan_session", side_effect=RuntimeError),
              patch("wuwa_score.scanner.time.perf_counter", side_effect=[0, 1, 2, 3, 5, 65]),
              self.assertLogs(level="ERROR")):
            scan_live(queue.SimpleQueue(), stop)
        self.assertEqual([call.args[0] for call in stop.wait.call_args_list], [1, 2, 1])

    def test_recovers_from_load_and_cpu_inference_failures(self):
        frames = [sample(10)[0]] * 5
        stop = Mock(is_set=lambda: not frames)
        updates = queue.SimpleQueue()
        broken = Mock()
        broken.read.side_effect = RuntimeError("inference")
        healthy = Mock(roster_seen=False)
        healthy.read.return_value = None
        with (patch("wuwa_score.ocr.EchoReader", side_effect=[RuntimeError("load"), broken, healthy]),
              self.assertLogs(level="ERROR")):
            scan_live(updates, stop, capture=lambda: (frames.pop(0), GAME))
        healthy.read.assert_called_once()
        events = [updates.get() for _ in range(updates.qsize())]
        self.assertEqual(sum("自动重试" in event.status and event.clear for event in events), 2)
        self.assertIn("请打开", events[-1].status)

    def test_signature_follows_a_value_change_but_ignores_overlay_and_brightness(self):
        first, echo = sample(10)
        second, _ = sample(14)
        before = echo_panel_signature(first, echo)
        decorated = ImageEnhance.Brightness(first).enhance(0.94)
        ImageDraw.Draw(decorated).rectangle((1180, 196, 1274, 216), fill="#7ce5d4")
        self.assertFalse(echo_panel_changed(before, echo_panel_signature(decorated, echo)))
        self.assertTrue(echo_panel_changed(before, echo_panel_signature(second, echo)))

    def test_moving_model_does_not_open_comparison_or_discard_right_panel(self):
        first, echo = sample(10, card=170)
        frames = []
        for offset in (0, 1, 3, 6, 1, 0, -5, -3):
            frame = first.copy()
            draw = ImageDraw.Draw(frame)
            # Pale stone passes through both comparison icon boxes and the
            # space between them, with a moving bright edge on its right.
            draw.rectangle((940 + offset, 186, 1000 + offset, 265), fill="#cac6bd")
            draw.rectangle((995 + offset, 186, 1000 + offset, 265), fill="white")
            self.assertFalse(comparison_icons_visible(frame))
            self.assertFalse(echo_panel_changed(echo_panel_signature(first, echo),
                                                echo_panel_signature(frame, echo)))
            frames.append(frame)
        updates = queue.SimpleQueue()
        reader = Mock(equipped_names=())
        reader.read.return_value = echo
        with patch("wuwa_score.ocr.EchoReader", return_value=reader):
            scan_live(updates, Mock(is_set=lambda: not frames), capture=lambda: (frames.pop(0), GAME))
        events = [updates.get() for _ in range(updates.qsize())]
        reader.read.assert_called_once()
        self.assertEqual(events[-1].echo, echo)
        self.assertFalse(any(event.analyzing for event in events))

    def test_colored_model_behind_stat_label_does_not_hide_white_text_changes(self):
        first, echo = sample(10)
        before = echo_panel_signature(first, echo)
        draw = ImageDraw.Draw(first)
        draw.rectangle((1290, 198, 1330, 215), fill="#ffdd44")
        self.assertFalse(echo_panel_changed(before, echo_panel_signature(first, echo)))
        draw.rectangle((1295, 198, 1303, 215), fill="#eeeeee")
        self.assertTrue(echo_panel_changed(before, echo_panel_signature(first, echo)))

    def test_bright_motion_between_columns_does_not_invalidate_the_panel(self):
        first, echo = sample(10, card=170)
        echo = replace(echo, anchors=(StatAnchor(0.8, 0.23, 0.86, 0.96),
                                      StatAnchor(0.8, 0.265, 0.86, 0.96)))
        motion = first.copy()
        ImageDraw.Draw(motion).rectangle((1410, 199, 1435, 212), fill="#eeeeee")
        self.assertFalse(echo_panel_changed(echo_panel_signature(first, echo),
                                            echo_panel_signature(motion, echo)))

    def test_switch_clears_previous_score_and_discards_an_overtaken_result(self):
        first, second, third = (sample(value, card=card)
                                for value, card in ((10, 170), (14, 286), (19, 402)))
        frames = [first, first, first, first, second, third, third, third, third]
        updates = queue.SimpleQueue()
        stop = Mock(is_set=lambda: not frames)
        reader = Mock(equipped_names=())

        def read(image, *, prefer_tuning, reference):
            echo = next(echo for pixels, echo in (first, second, third) if pixels is image)
            if image is third[0]:
                self.assertIn("OCR", updates.get_nowait().status)
                self.assertEqual(updates.get_nowait().echo, first[1])
                pending = updates.get_nowait()
                self.assertEqual(pending.status, ANALYZING_ECHO)
                self.assertTrue(pending.analyzing and pending.clear)
            return echo

        def capture():
            return frames.pop(0)[0], GAME

        reader.read.side_effect = read
        with patch("wuwa_score.ocr.EchoReader", return_value=reader):
            scan_live(updates, stop, capture=capture)

        self.assertEqual([call.args[0] for call in reader.read.call_args_list], [first[0], third[0]])
        self.assertEqual(updates.get_nowait().echo, third[1])
        self.assertTrue(updates.empty())

    def test_brief_transition_to_tuning_preserves_the_equipped_character(self):
        details, echo = sample(10)
        tuning = Image.new("RGB", details.size, "#202838")
        blank = tuning.copy()
        names = ("守岸人",)
        frames = [details, details, details, blank, tuning, tuning]
        updates = queue.SimpleQueue()
        stop = Mock(is_set=lambda: not frames)
        reader = Mock(equipped_names=())

        def read(image, *, prefer_tuning, reference):
            if image is details:
                reader.equipped_names = names
                return echo
            if image is blank:
                reader.equipped_names = ()
                return None
            self.assertEqual(reader.equipped_names, names)
            return Echo(echo.cost, echo.main_rows, (), equipped_names=names,
                        anchors=(StatAnchor(0.12, 0.23), StatAnchor(0.12, 0.265)))

        reader.read.side_effect = read
        with patch("wuwa_score.ocr.EchoReader", return_value=reader):
            scan_live(updates, stop, capture=lambda: (frames.pop(0), GAME))

        seen = [updates.get_nowait() for _ in range(4)]
        self.assertEqual(seen[2].status, ANALYZING_ECHO)
        self.assertEqual(seen[3].echo.equipped_names, names)
        self.assertTrue(updates.empty())

    @staticmethod
    def tuning_frames():
        base = Image.new("RGB", GAME.bounds[2:], "#202838")
        draw = ImageDraw.Draw(base)
        draw.rectangle((175, 125, 260, 148), fill="#f6df83")
        draw.rectangle((176, 170, 195, 180), fill="white")
        for y in (228, 264):
            draw.rectangle((214, y - 7, 248, y + 7), fill="#cccccc")
            draw.rectangle((503, y - 7, 540, y + 7), fill="#cccccc")
        # When selecting XP, the locked +5 row lights up without changing glyphs.
        draw.rectangle((214, 291, 239, 305), fill="#777777")
        echo = Echo(3, (StatRow("攻击%", 6, "6%"), StatRow("攻击", 20, "20")), (),
                    anchors=(StatAnchor(.13, .253, .16, .34), StatAnchor(.13, .293, .16, .34)))
        tooltip = base.copy()
        ImageDraw.Draw(tooltip).rectangle((318, 171, 775, 839), fill="#161819")
        hover = Image.blend(base, tooltip, .25)
        preview = base.copy()
        draw = ImageDraw.Draw(preview)
        draw.rectangle((214, 291, 239, 305), fill="#dddddd")
        draw.rectangle((237, 170, 274, 185), fill="#f6df83")
        draw.rectangle((380, 215, 548, 276), fill="#ffe59c")
        return echo, base, tooltip, hover, preview

    def test_max_level_badge_allows_stable_panel_review(self):
        echo, base, *_ = self.tuning_frames()
        draw = ImageDraw.Draw(base)
        draw.rectangle((217, 169, 252, 184), fill="#f7eba6")
        draw.text((221, 170), "MAX", fill="#202838")
        draw.rectangle((175, 194, 548, 199), fill="#f6df83")
        for size in ((1280, 720), (1600, 900), (1920, 1080)):
            signature = echo_panel_signature(base.resize(size), echo)
            self.assertFalse(material_preview(signature, signature))

    def test_material_preview_does_not_starve_a_pending_review(self):
        from wuwa_score.review import CHECKING, UNCERTAIN, cell_image, review_cells

        echo, base, tooltip, _, preview = self.tuning_frames()
        echo = replace(echo, confidences=(.99, .75))
        for initial, overlay, answer, final, attempts in (
            (base, tooltip, "20", "", 1),
            (preview, preview, "20", "", 1),
            (base, preview, "?", UNCERTAIN, 2),
        ):
            with self.subTest(initial_preview=initial is preview, final=final):
                frames = [initial, initial] + [overlay] * 12
                reader = Mock(equipped_names=(), panel_seen=True, roster_seen=False)
                reader.read.return_value = echo
                recognize = reader.model.text_recognizer
                recognize.return_value = [("攻击", .99), (answer, .99)]
                updates = queue.SimpleQueue()
                with patch("wuwa_score.ocr.EchoReader", return_value=reader):
                    scan_live(updates, Mock(is_set=lambda: not frames), capture=lambda: (frames.pop(0), GAME))
                events = [updates.get() for _ in range(updates.qsize())]
                self.assertEqual([event.echo.review for event in events if event.echo], [CHECKING, final])
                reader.read.assert_called_once()
                self.assertEqual(recognize.call_count, attempts)
                expected = cell_image(review_cells(initial, echo.anchors[1])[1])
                self.assertTrue((recognize.call_args_list[0].args[0][1] == expected).all())

    def test_preview_rechecks_pending_score_without_accepting_upgraded_values(self):
        from wuwa_score.review import UNCERTAIN

        echo, base, _, _, preview = self.tuning_frames()
        pending = replace(echo, confidences=(.99, .75))
        upgraded = replace(echo, main_rows=(echo.main_rows[0], StatRow("攻击", 100, "100")))
        for fresh, expected in ((echo, ""), (upgraded, UNCERTAIN), (pending, UNCERTAIN)):
            with self.subTest(fresh=fresh):
                frames = [base, base] + [preview] * 18
                reader = Mock(equipped_names=(), panel_seen=True, roster_seen=False)
                reader.read.side_effect = [pending, fresh]
                reader.model.text_recognizer.return_value = []
                updates = queue.SimpleQueue()
                with patch("wuwa_score.ocr.EchoReader", return_value=reader), patch(
                        "wuwa_score.scanner.time.monotonic", side_effect=lambda: 30 - len(frames)):
                    scan_live(updates, Mock(is_set=lambda: not frames), capture=lambda: (frames.pop(0), GAME))
                events = [updates.get() for _ in range(updates.qsize())]
                panels = [event.echo for event in events if event.echo]
                self.assertIn(UNCERTAIN, [panel.review for panel in panels])
                self.assertEqual(panels[-1].review, expected)
                self.assertEqual(panels[-1].main_rows, echo.main_rows)
                self.assertEqual(reader.read.call_count, 2)

    def test_material_hover_fill_and_removal_reuse_confirmed_tuning_score(self):
        echo, base, tooltip, hover, preview = self.tuning_frames()
        for size in ((1280, 720), (1600, 900), (1920, 1080)):
            before = echo_panel_signature(base.resize(size), echo)
            self.assertTrue(material_preview(before, echo_panel_signature(preview.resize(size), echo)))
            for region in ((175, 125, 260, 148), (176, 170, 195, 180), (214, 221, 248, 235)):
                changed = preview.copy()
                ImageDraw.Draw(changed).rectangle(region, fill="#202838")
                self.assertFalse(material_preview(before, echo_panel_signature(changed.resize(size), echo)))
        upgraded = preview.copy()
        draw = ImageDraw.Draw(upgraded)
        draw.rectangle((210, 291, 272, 308), fill="white")
        draw.rectangle((505, 291, 543, 308), fill="white")
        result = replace(echo, sub_rows=(StatRow("暴击", 7.5, "7.5%"),),
                         anchors=(*echo.anchors, StatAnchor(.13, .333, .17, .34)))
        for latest in (base, hover):
            with self.subTest(tooltip_during_ocr=latest is hover):
                frames = [base, base, latest, hover] + [tooltip] * 10 + [preview, hover, base] * 3 + [upgraded] * 4
                reader = Mock(equipped_names=(), panel_seen=True, roster_seen=False)
                reader.read.side_effect = lambda frame, **kw: result if frame is upgraded else echo
                updates = queue.SimpleQueue()
                with patch("wuwa_score.ocr.EchoReader", return_value=reader):
                    scan_live(updates, Mock(is_set=lambda: not frames), capture=lambda: (frames.pop(0), GAME))
                events = [updates.get() for _ in range(updates.qsize())]
                self.assertEqual([event.echo for event in events if event.echo], [echo, result])
                self.assertFalse(any(event.analyzing or event.clear for event in events))
                self.assertEqual([call.args[0] for call in reader.read.call_args_list], [base, upgraded, upgraded])

    def test_one_bad_read_keeps_score_and_a_changed_value_requires_confirmation(self):
        first, original = sample(10, card=170)
        second, changed = sample(14, card=170)
        frames = [first, first, first, second, second, first, first, second, second, second, second]
        updates = queue.SimpleQueue()
        stop = Mock(is_set=lambda: not frames)
        reader = Mock(equipped_names=(), panel_seen=True)
        reader.read.side_effect = [original, changed, original, changed, changed]
        with patch("wuwa_score.ocr.EchoReader", return_value=reader):
            scan_live(updates, stop, capture=lambda: (frames.pop(0), GAME))

        self.assertIn("OCR", updates.get_nowait().status)
        self.assertEqual(updates.get_nowait().echo, original)
        self.assertEqual(updates.get_nowait().echo, changed)
        self.assertTrue(updates.empty())
        self.assertEqual(reader.read.call_count, 5)

    def test_sustained_occlusion_hides_unconfirmed_score_until_recovery(self):
        frame, echo = sample(10, card=170)
        covered, _ = sample(14, card=170)
        frames = [frame, frame, frame, covered, covered, frame, frame]
        updates = queue.SimpleQueue()
        stop = Mock(is_set=lambda: not frames)
        reader = Mock(equipped_names=(), panel_seen=True)
        reader.read.side_effect = [echo, None, None, echo]
        with patch("wuwa_score.ocr.EchoReader", return_value=reader):
            scan_live(updates, stop, capture=lambda: (frames.pop(0), GAME))

        self.assertIn("OCR", updates.get_nowait().status)
        self.assertEqual(updates.get_nowait().echo, echo)
        self.assertTrue(updates.empty())

    def test_persistent_lost_row_cannot_be_republished_as_an_extra_free_slot(self):
        frame, base = sample(10, card=170)
        complete = replace(base, sub_rows=(StatRow("暴击", 7.5, "7.5%"),),
                           anchors=base.anchors + (StatAnchor(.8, .30),), stat_end=.35)
        truncated = replace(base, stat_end=.35)
        covered, _ = sample(14, card=170)
        frames = [frame] * 3 + [covered] * 8 + [frame] * 2
        updates = queue.SimpleQueue()
        reader = Mock(equipped_names=(), panel_seen=True)
        reader.read.side_effect = [complete] + [truncated] * 8 + [complete]
        with patch("wuwa_score.ocr.EchoReader", return_value=reader):
            scan_live(updates, Mock(is_set=lambda: not frames), capture=lambda: (frames.pop(0), GAME))
        events = [updates.get_nowait() for _ in range(updates.qsize())]
        self.assertEqual([event.echo for event in events if event.echo], [complete, complete])
        self.assertEqual(events[2].status, PARTIAL_ECHO)

    def test_visible_panel_with_missing_rows_reports_partial_then_recovers(self):
        frame, echo = sample(10, card=170)
        covered, _ = sample(14, card=170)
        frames = [frame] * 3 + [covered] * 6 + [frame] * 2
        updates = queue.SimpleQueue()
        reader = Mock(equipped_names=(), panel_seen=True)
        reader.read.side_effect = [echo] + [None] * 6 + [echo]
        with patch("wuwa_score.ocr.EchoReader", return_value=reader):
            scan_live(updates, Mock(is_set=lambda: not frames), capture=lambda: (frames.pop(0), GAME))
        events = list(updates.get_nowait() for _ in range(updates.qsize()))
        self.assertEqual(len(events), 4)
        self.assertEqual(events[2].status, PARTIAL_ECHO)
        self.assertTrue(events[2].clear and events[2].analyzing)
        self.assertEqual(events[3].echo, echo)

    @patch("wuwa_score.scanner.BURST_ENABLED", True)
    def test_startup_on_empty_selection_does_not_warm_detector_on_inventory(self):
        frame, echo = sample(10, card=170)
        transition = frame.copy()
        ImageDraw.Draw(transition).rectangle((1250, 165, 1599, 290), fill="black")
        frames = [transition] * 5 + [frame] * 2
        reader = Mock(equipped_names=())
        reader.read.return_value = echo
        stop = Mock(is_set=lambda: not frames)
        updates = queue.SimpleQueue()
        with patch("wuwa_score.ocr.EchoReader", return_value=reader):
            scan_live(updates, stop, capture=lambda: (frames.pop(0), GAME))
        reader.read.assert_called_once_with(frame, prefer_tuning=False, reference=None)
        self.assertEqual([call.args[0] for call in stop.wait.call_args_list][:4], [.016] * 4)

    @patch("wuwa_score.scanner.BURST_ENABLED", True)
    def test_switch_clears_before_blank_frames_and_returns_to_idle(self):
        first, old = sample(10, card=170)
        new, changed = sample(14, card=400)
        hidden = new.copy()
        ImageDraw.Draw(hidden).rectangle((1250, 170, 1599, 290), fill="#202838")
        frames = [first] * 3 + [hidden] * 4 + [new] * 48
        updates = queue.SimpleQueue()
        stop = Mock(is_set=lambda: not frames)
        reader = Mock(equipped_names=())
        reader.read.side_effect = [old, changed]
        with patch("wuwa_score.ocr.EchoReader", return_value=reader):
            scan_live(updates, stop, capture=lambda: (frames.pop(0), GAME))
        events = [updates.get() for _ in range(updates.qsize())]
        self.assertEqual([call.args[0] for call in reader.read.call_args_list], [first, new])
        self.assertEqual(events[-3].echo, old)
        self.assertTrue(events[-2].clear and events[-2].analyzing)
        self.assertEqual(events[-1].echo, changed)
        waits = [call.args[0] for call in stop.wait.call_args_list]
        self.assertIn(.016, waits)
        self.assertIn(.032, waits)
        self.assertEqual(waits[-1], .15)

    @patch("wuwa_score.scanner.BURST_ENABLED", True)
    def test_blank_wait_is_bounded_even_if_the_value_column_never_lights_up(self):
        first, old = sample(10, card=170)
        hidden, _ = sample(14, card=400)
        ImageDraw.Draw(hidden).rectangle((1250, 170, 1599, 290), fill="black")
        frames = [first] * 3 + [hidden] * 7
        reader = Mock(equipped_names=())
        reader.read.side_effect = [old, None]
        with patch("wuwa_score.ocr.EchoReader", return_value=reader):
            scan_live(queue.SimpleQueue(), Mock(is_set=lambda: not frames),
                      capture=lambda: (frames.pop(0), GAME))
        self.assertEqual(reader.read.call_count, 2)

    def test_idle_intervals_reset_on_motion_and_focus_change(self):
        frame, echo = sample(10, card=170)
        other, _ = sample(10, card=400)
        frames = [frame] * 6 + [other, None]
        stop = Mock(is_set=lambda: not frames)
        reader = Mock(equipped_names=(), panel_seen=True)
        reader.read.return_value = echo

        def capture():
            image = frames.pop(0)
            return (image, GAME) if image is not None else None

        with (patch("wuwa_score.ocr.EchoReader", return_value=reader),
              patch("wuwa_score.scanner.time") as clock):
            clock.monotonic.side_effect = [0, 0, 3, 10]
            scan_live(queue.SimpleQueue(), stop, capture=capture)
        self.assertEqual([call.args[0] for call in stop.wait.call_args_list],
                         [0.15, 0.15, 0.3, 0.5, 0.08, 0.9])

    def test_cpu_start_defers_gpu_until_requested_and_reuses_model(self):
        preference = threading.Event()
        reader = Mock(equipped_names=(), model=object(), panel_seen=False)
        reader.read.return_value = None
        frame, _ = sample(10)
        switches = [True, False, True, False]
        stop = Mock(is_set=lambda: not switches)
        gpu = object()

        def capture():
            if len(switches) == 4:
                load.assert_not_called()
            if switches.pop(0):
                preference.set()
            else:
                preference.clear()
            return frame, GAME

        with (patch("wuwa_score.directml.hardware_devices", return_value=[object()]),
              patch("wuwa_score.ocr.load_gpu_model", return_value=gpu) as load,
              patch("wuwa_score.ocr.EchoReader", return_value=reader) as constructor):
            scan_live(queue.SimpleQueue(), stop, capture=capture, prefer_gpu=preference)
        constructor.assert_called_once_with()
        load.assert_called_once_with()
        self.assertEqual([call.args[0] for call in reader.use_model.call_args_list],
                         [gpu, reader.model, gpu])

    def test_failed_gpu_load_falls_back_once(self):
        preference = threading.Event()
        preference.set()
        frames = [sample(10)[0]] * 3
        updates = queue.SimpleQueue()
        reader = Mock(equipped_names=(), panel_seen=False)
        reader.read.return_value = None
        with (patch("wuwa_score.directml.hardware_devices", return_value=[object()]),
              patch("wuwa_score.ocr.load_gpu_model", return_value=None) as load,
              patch("wuwa_score.ocr.EchoReader", return_value=reader) as constructor):
            scan_live(updates, Mock(is_set=lambda: not frames),
                      capture=lambda: (frames.pop(0), GAME), prefer_gpu=preference)
        load.assert_called_once_with()
        constructor.assert_called_once_with()
        self.assertEqual(updates.get_nowait(), GpuStatus(True))
        self.assertEqual(updates.get_nowait(), GpuStatus(False))

    def test_gpu_error_disables_gpu_and_retries_the_frame_on_cpu(self):
        image, echo = sample(10)
        frames = [image] * 4
        stop = Mock(is_set=lambda: not frames)
        gpu, cpu = object(), object()
        reader = Mock(model=cpu, equipped_names=())
        reader.read.side_effect = [RuntimeError("DirectML failed"), echo]
        updates = queue.SimpleQueue()
        preference = threading.Event()
        preference.set()

        with (patch("wuwa_score.ocr.EchoReader", return_value=reader) as constructor,
              patch("wuwa_score.directml.hardware_devices", return_value=[object()]),
              patch("wuwa_score.ocr.load_gpu_model", return_value=gpu),
              self.assertLogs(level="ERROR")):
            scan_live(updates, stop, capture=lambda: (frames.pop(0), GAME), prefer_gpu=preference)

        self.assertEqual([args for args, _ in constructor.call_args_list], [(gpu,), ()])
        reader.use_model.assert_called_once_with(cpu)
        self.assertEqual(updates.get_nowait(), GpuStatus(True))
        self.assertEqual(updates.get_nowait(), GpuStatus(True, active=True))
        self.assertIn("OCR", updates.get_nowait().status)
        self.assertEqual(updates.get_nowait(), GpuStatus(False))
        self.assertEqual(updates.get_nowait().echo, echo)
        self.assertTrue(updates.empty())
