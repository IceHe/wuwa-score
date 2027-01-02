"""Background game capture, OCR recovery and live recognition state."""

from dataclasses import dataclass, field, replace
from itertools import count
import logging
import os
import time
import threading

from .capture import ClientCapture, GameWindow, capture_game
from .convene import ConveneReader, PlayerIdReader, Pulls
from .paths import CACHE
from .recognition import Echo
from .review import CHECKING, UNCERTAIN, Review, provisional, review_status
from .timing import timings

PULL_BALANCES = CACHE / "convene-balances.json"
ANALYZING_ECHO = "正在分析新声骸…"
PARTIAL_ECHO = "部分词条暂未识别"
CARD_SETTLE_INTERVAL = 0.08
WATCH_INTERVAL = 0.15
SEARCH_INTERVAL = 0.5
BACKGROUND_INTERVAL = 0.9
OCCLUSION_GRACE_FRAMES = 5
BURST_ENABLED = os.environ.get("WUWA_OCR_BURST", "1") != "0"


@dataclass(frozen=True)
class Update:
    status: str
    echo: Echo | None = None
    clear: bool = False
    game: GameWindow | None = None
    analyzing: bool = False
    keep_left: bool = False
    left_only: Echo | None = None
    pulls: Pulls | None = None
    sequence: int = field(default=0, compare=False)
    started: float | None = field(default=None, compare=False)
    queued: float | None = field(default=None, compare=False)
    detail: object = field(default=None, compare=False, repr=False)
    selected_role: str | None = None
    account: str | None = None


@dataclass(frozen=True)
class GpuStatus:
    available: bool
    active: bool = False


def _detail_values_visible(image):
    """A transition may expose the new selection before drawing the numbers."""
    width, height = image.size
    unit = min(width, height * 16 / 9)
    band = image.crop((width - round(.10 * unit), round(.213 * height),
                       width - round(.022 * unit), round(.28 * height)))
    return band.convert("L").getextrema()[1] >= 145


def _watch_interval(stable_since):
    idle = 0 if stable_since is None else time.monotonic() - stable_since
    if idle >= 10:
        return 0.5
    if idle >= 3:
        return 0.3
    return WATCH_INTERVAL


def _status(echo):
    state = review_status(echo)
    if state:
        return ("暂估 · " if echo.review else "左侧暂估 · ") + state
    return "已识别右侧声骸，左侧暂未识别" if echo.comparison_pending else "已识别当前声骸"


def _echo_values(echo):
    return (echo.cost, echo.equipped_slot, echo.equipped_names, echo.context_role_id, echo.comparison_pending,
            _echo_values(echo.comparison_left) if echo.comparison_left else None,
            tuple((row.stat_name, row.value) for row in echo.main_rows + echo.sub_rows))


def _missing_rows(candidate, reference):
    if candidate.comparison_left and reference.comparison_left:
        if _missing_rows(candidate.comparison_left, reference.comparison_left):
            return True
    if len(candidate.sub_rows) >= len(reference.sub_rows):
        return False
    # A shorter detail panel moves the skill heading upward. A row that
    # disappeared inside the same span is usually a missed OCR line.
    return (candidate.stat_end is None or reference.stat_end is None
            or reference.stat_end - candidate.stat_end < 0.02)


class SlotWatch:
    """Invalidate a displayed equipment score even while OCR is blocked."""

    def __init__(self, updates, sequence):
        self.updates = updates
        self.sequence = sequence
        self.lock = threading.Lock()
        self.changed = threading.Event()
        self.closed = threading.Event()
        self.target = None

    def observe(self, target, slot):
        game, old = target
        if slot is None or slot == old:
            return
        with self.lock:
            if self.target is not target or self.closed.is_set():
                return
            self.target = None
            self.changed.set()
            self.updates.put(Update(ANALYZING_ECHO, clear=True, game=game, analyzing=True,
                                    sequence=next(self.sequence), queued=timings.start()))
            logging.debug("Equipment slot changed %d -> %d", old, slot)

    def run(self):
        from .capture import foreground_game
        from .ocr import equipped_slot, slot_bounds
        from PIL import Image
        try:
            from mss import MSS
        except ImportError:
            return  # Older installations still check slots on each OCR frame.
        try:
            with MSS() as screen:
                while not self.closed.wait(.025):
                    target = self.target
                    if target is None:
                        continue
                    game, _ = target
                    if foreground_game() != game:
                        continue
                    x, y, right, bottom = game.bounds
                    l, t, r, b = slot_bounds(right - x, bottom - y)
                    tick = timings.start()
                    shot = screen.grab((x + l, y + t, x + r, y + b))
                    strip = Image.frombytes("RGB", shot.size, shot.rgb)
                    self.observe(target, equipped_slot(strip))
                    timings.end("slot_probe", tick)
        except Exception:
            logging.exception("Equipment watcher stopped, continuing with frame checks")


def scan_live(updates, stop, capture=capture_game, *, prefer_gpu=None, rescan=None, loadout_active=None):
    # Restart with fresh models and no stale signatures after a failed scan.
    delay = 1
    sequence = count(1)
    while not stop.is_set():
        started = time.perf_counter()
        try:
            watch = SlotWatch(updates, sequence)
            client = ClientCapture() if capture is capture_game else None
            if client is not None:
                threading.Thread(target=watch.run, daemon=True, name="Echo slot").start()
            try:
                _scan_session(updates, stop, client or capture, prefer_gpu, sequence, watch, rescan, loadout_active)
            finally:
                with watch.lock:
                    watch.target = None
                    watch.closed.set()
                if client is not None:
                    client.close()
            return
        except Exception:
            if time.perf_counter() - started >= 30:
                delay = 1
            logging.exception("Live scan failed")
            updates.put(Update(f"识别异常，{delay} 秒后自动重试", clear=True, sequence=next(sequence)))
            stop.wait(delay)
            delay = min(delay * 2, 8)


def _scan_session(updates, stop, capture, prefer_gpu, sequence, watch, rescan=None, loadout_active=None):
    reader = None
    cpu_model = None
    gpu_model = None
    gpu_active = gpu_available = False
    stable_since = None
    previous = None
    scored = None
    scored_signature = None
    pending = None
    missed = 0
    prefer_tuning = False
    retry_transition = False
    settling = None
    last_game = None
    convene = ConveneReader(PULL_BALANCES)
    player = PlayerIdReader()
    account = None
    last_account = None

    retry_review_at = None
    preview_rechecked = False
    retried_review = False
    review = None
    started = None
    quick_probes = 0
    blank_probes = 5 if BURST_ENABLED else 0

    retry_pending = False

    def publish(update):
        nonlocal previous, retry_pending
        if update.echo is not None or update.selected_role:
            update = replace(update, account=account)
        with watch.lock:
            if watch.changed.is_set() or update == previous:
                return
            watch.target = None
            if update.echo is not None and scored_signature is not None and scored_signature.slot is not None:
                watch.target = (update.game, scored_signature.slot)
            detail = None
            if (update.echo and not update.echo.review and update.echo.anchors
                    and update.echo.anchors[0].left > .5 and hasattr(image, "crop")):
                detail = image
            updates.put(replace(update, sequence=next(sequence), started=started, queued=timings.start(),
                                detail=detail))
            if retry_pending and not update.analyzing:
                logging.getLogger(__name__).info("重新识别结果 · %s", "已识别声骸" if update.echo else update.status)
                retry_pending = False
            previous = update

    def take_frame():
        try:
            tick = timings.start()
            frame = capture()
            timings.end("capture", tick)
        except OSError:
            publish(Update("暂时无法截取画面，正在重试"))
            return None
        if frame is None:
            publish(Update("等待鸣潮切换到前台"))
        return frame

    def start_switch(game, *, keep_left=False, notify=True):
        nonlocal scored, pending, missed, retry_transition, review, started, blank_probes
        started = timings.start()
        review = None
        scored = pending = None
        missed = 0
        retry_transition = True
        blank_probes = 5 if BURST_ENABLED else 0
        if notify:
            publish(Update(ANALYZING_ECHO, clear=True, game=game, analyzing=True, keep_left=keep_left))

    if prefer_gpu is not None:
        try:
            from .directml import hardware_devices
            gpu_available = bool(hardware_devices())
        except Exception:
            logging.getLogger(__name__).info("DirectML probe unavailable", exc_info=True)
        updates.put(GpuStatus(gpu_available))

    while not stop.is_set():
        if rescan is not None and rescan.is_set():
            rescan.clear()
            retry_pending = True
            logging.getLogger(__name__).info("扫描器收到请求，开始重新识别")
            previous = settling = None
            start_switch(last_game)
        if watch.changed.is_set():
            watch.changed.clear()
            # The observer has already sent the clear. Drop any in-flight
            # result and its reference before reading the latest selection.
            previous = None
            settling = None
            start_switch(last_game, notify=False)
            # The ring can move before the stat panel has finished switching.
            stop.wait(CARD_SETTLE_INTERVAL)
        # Only consecutive unchanged scans carry the idle timer forward.
        previous_since, stable_since = stable_since, None
        requested = gpu_available and prefer_gpu.is_set()
        if requested and gpu_model is None:
            from .ocr import load_gpu_model
            gpu_model = load_gpu_model()
            if gpu_model is None:
                gpu_available = requested = False
                updates.put(GpuStatus(False))
        if requested != gpu_active:
            if scored:
                scored = pending = review = None
            previous_since = None
            gpu_active = requested
            if reader is not None:
                if not gpu_active and cpu_model is None:
                    cpu_model = EchoReader().model
                reader.use_model(gpu_model if gpu_active else cpu_model)
            updates.put(GpuStatus(True, active=gpu_active))
        frame = take_frame()
        if frame is None:
            if review:
                scored = review = None
            settling = None
            quick_probes = 0
            convene.reset()
            retry_transition = False
            pending = None
            stop.wait(BACKGROUND_INTERVAL)
            continue
        image, game = frame
        try:
            if reader is None:
                publish(Update("正在加载 OCR 模型…"))
                from .ocr import (EchoReader, _selected_card, comparison_icons_visible, echo_identity_changed,
                                  echo_panel_changed, echo_panel_signature, material_preview)
                reader = EchoReader(gpu_model) if gpu_active else EchoReader()
                reader.slot_changed = watch.changed
                if not gpu_active:
                    cpu_model = reader.model
                # Load takes longer than one scan. Discard the pre-load frame.
                continue
            if last_game is not None and last_game.hwnd != game.hwnd:
                convene.reset()
                reader.reset_resonator()
                reader.equipped_names = ()
            last_game = game
            # While scrolling, poll only the selection border before running any OCR.
            if settling is not None:
                previous_game, selection = settling
                settling = None
                if previous_game == game:
                    card = _selected_card(image)
                    if card is None or echo_identity_changed(selection, replace(selection, card=card)):
                        if card is not None:
                            settling = game, replace(selection, card=card)
                        stop.wait(CARD_SETTLE_INTERVAL)
                        continue
            # At startup there is no prior signature to signal a switch.
            # A selected card with blank values is often the transition frame:
            # avoid warming the full detector on the inventory grid.
            if scored is None and blank_probes and not prefer_tuning:
                if not _detail_values_visible(image) and (retry_transition or _selected_card(image) is not None):
                    blank_probes -= 1
                    stop.wait(.016)
                    continue
                blank_probes = 0
            if loadout_active is not None and loadout_active.is_set():
                current = player.read(image, reader.model)
                if current != account:
                    scored = pending = review = None
                    if current and last_account and current != last_account:
                        reader.reset_resonator()
                    account = current
                    if current:
                        last_account = current
            else:
                account = None
            previous_bar = convene.stable
            pulls = convene.read(image, reader.model)
            if pulls is not None:
                scored = pending = review = None
                quick_probes = 0
                missed = 0
                retry_transition = prefer_tuning = False
                reader.reset_resonator()
                reader.equipped_names = ()
                update = Update("唤取 · 抽数统计", clear=True, game=game, pulls=pulls)
                if convene.stable is not None and previous_bar == convene.stable and previous == update:
                    stable_since = previous_since if previous_since is not None else time.monotonic()
                publish(update)
                stop.wait(_watch_interval(stable_since))
                continue
            if scored is not None:
                if game != scored.game:
                    start_switch(game)
                else:
                    # The selected card and right stats can stay identical across toggles.
                    # Clear old badges before reading the newly exposed value column.
                    if scored.echo.anchors[0].left > .5 and (
                            comparison_icons_visible(image) != (scored.echo.comparison_left is not None
                                                                or scored.echo.comparison_pending)):
                        start_switch(game)
                        stop.wait(.016 if BURST_ENABLED else WATCH_INTERVAL)
                        continue
                    observed = echo_panel_signature(image, scored.echo)
                    preview = prefer_tuning and material_preview(scored_signature, observed)
                    # Preview moves the current values to a different column. Re-read
                    # the panel once instead of sampling projected values at old anchors.
                    check_preview = (preview and not preview_rechecked and review is None
                                     and retry_review_at is not None and time.monotonic() >= retry_review_at)
                    if preview:
                        pending = None
                        missed = 0
                        if review is None and not check_preview:
                            publish(scored)
                            stop.wait(WATCH_INTERVAL)
                            continue
                        # Finish the bounded review against the original cells.
                        # Never let preview digits replace the clean reference.
                        observed = scored_signature
                    # The worn ring can arrive after the stats. A cached read
                    # without a ring cannot identify a loadout slot.
                    slot_appeared = scored_signature.slot is None and observed.slot is not None
                    if slot_appeared or echo_identity_changed(scored_signature, observed):
                        count = observed.left_count
                        keep_left = False
                        if count and count == scored_signature.left_count:
                            keep_left = not echo_panel_changed(
                                replace(scored_signature, stats=scored_signature.stats[-count:]),
                                replace(observed, stats=observed.stats[-count:]))
                        start_switch(game, keep_left=keep_left)
                        if observed.card is not None:
                            settling = game, observed
                            # If the selection moved before the numbers did, keep
                            # the full settling delay to avoid publishing old stats.
                            changed = echo_panel_changed(scored_signature, observed)
                            stop.wait(.016 if BURST_ENABLED and changed else CARD_SETTLE_INTERVAL)
                            continue
                    elif pending is None and not missed and not echo_panel_changed(scored_signature, observed):
                        if (review is None and retry_review_at is not None and not preview and
                                time.monotonic() >= retry_review_at and review_status(scored.echo) == UNCERTAIN):
                            retry_review_at = None
                            retried_review = True
                            review = Review(provisional(scored.echo), image, tight=True)
                        if review is not None or check_preview:
                            tick = timings.start()
                            if check_preview:
                                preview_rechecked = True
                                candidate = scored.echo
                            else:
                                candidate = review.step(None if preview else image, reader.model)
                            if check_preview or (retried_review and not preview and review_status(candidate) == UNCERTAIN):
                                # A stale row crop can fail repeatedly. Require a full, independently
                                # confident read of the same stats before removing the warning.
                                saved_names = reader.equipped_names
                                fresh = provisional(reader.read(image, prefer_tuning=prefer_tuning, reference=None))
                                if fresh and not review_status(fresh) and _echo_values(fresh) == _echo_values(candidate):
                                    candidate = replace(fresh, anchors=candidate.anchors) if check_preview else fresh
                                    retry_review_at = None
                                else:
                                    reader.equipped_names = saved_names
                            timings.end("review", tick)
                            latest = take_frame()
                            if latest is None or latest[1] != game:
                                scored = review = None
                                continue
                            check = echo_panel_signature(latest[0], scored.echo)
                            if prefer_tuning and material_preview(observed, check):
                                # The review used the clean frame, not the newly opened tooltip.
                                check = observed
                            if (echo_identity_changed(observed, check) or echo_panel_changed(observed, check)
                                    or (scored.echo.anchors[0].left > .5 and
                                        comparison_icons_visible(latest[0]) !=
                                        (scored.echo.comparison_left is not None or scored.echo.comparison_pending))):
                                start_switch(game)
                                continue
                            state = review_status(candidate)
                            scored = replace(scored, echo=candidate, status=_status(candidate))
                            if state == UNCERTAIN and not retried_review and not check_preview:
                                retry_review_at = time.monotonic() + .6
                            if state != CHECKING:
                                review = None
                            publish(scored)
                            stop.wait(.016 if review or quick_probes else WATCH_INTERVAL)
                            continue
                        stable_since = previous_since if previous_since is not None else time.monotonic()
                        started = None
                        publish(scored)
                        if quick_probes:
                            quick_probes -= 1
                            stop.wait(.032 if quick_probes >= 8 else .070)
                        else:
                            if watch.target is None or not isinstance(capture, ClientCapture):
                                stop.wait(_watch_interval(stable_since))
                            else:
                                watch.changed.wait(_watch_interval(stable_since))
                        continue
            if watch.changed.is_set():
                continue
            review = None
            equipped_names = reader.equipped_names
            reference = scored.echo if scored is not None else None
            tick = timings.start()
            if not retry_transition and not pending:
                started = tick
            echo = reader.read(image, prefer_tuning=prefer_tuning, reference=reference)
            timings.end("read_gpu" if gpu_active else "read_cpu", tick)
            if watch.changed.is_set():
                reader.equipped_names = equipped_names
                continue
            signature = echo_panel_signature(image, echo) if echo is not None else None
        except Exception:
            if gpu_active and reader is not None:
                logging.exception("DirectML OCR failed, switching to OpenVINO CPU")
                gpu_active = gpu_available = False
                gpu_model = None
                if cpu_model is None:
                    cpu_model = EchoReader().model
                reader.use_model(cpu_model)
                if review:
                    scored = pending = review = None
                updates.put(GpuStatus(False))
                continue
            raise

        if reader.roster_seen is True:
            scored = pending = None
            missed = 0
            retry_transition = prefer_tuning = False
            # Only a confirmed portrait can start a new set before a slot is opened.
            role = reader.resonator.slot_role if reader.resonator.confirmed else None
            publish(Update("请打开声骸详情、强化或唤取页面", clear=True, selected_role=role,
                           game=game if role and account else None))
            stop.wait(WATCH_INTERVAL)
            continue
        if echo is not None and isinstance(reader.resonator.pending_role, str) and echo.anchors[0].left > .5:
            # Confirm a change of Rover attribute before publishing the new item's score.
            start_switch(game)
            stop.wait(WATCH_INTERVAL)
            continue
        if echo is not None and scored is not None:
            tuning = echo.anchors[0].left < 0.5
            if tuning != prefer_tuning:
                start_switch(game)
        if echo is None or (scored is not None and _missing_rows(echo, scored.echo)):
            pending = None
            if scored is not None:
                missed += 1
                if missed < OCCLUSION_GRACE_FRAMES:
                    reader.equipped_names = equipped_names
                    stop.wait(WATCH_INTERVAL)
                    continue
                # Hide the score but keep its row count while the panel is present.
                # Otherwise the next truncated read can look like a new, valid Echo.
                if reader.panel_seen is True:
                    reader.equipped_names = equipped_names
                else:
                    scored = None
            if retry_transition:
                # Keep the equipped character across a brief transition into tuning.
                reader.equipped_names = equipped_names
                retry_transition = False
                stop.wait(.03 if BURST_ENABLED else WATCH_INTERVAL)
                continue
            if reader.panel_seen is True:
                left = getattr(reader, "visible_left", None)
                if isinstance(left, Echo) and not provisional(left).review:
                    # The left column can be valid even before a right item was scored.
                    latest = take_frame()
                    if latest is None or latest[1] != game or not comparison_icons_visible(latest[0]):
                        continue
                    before = echo_panel_signature(image, left, secondary=True)
                    after = echo_panel_signature(latest[0], left, secondary=True)
                    if not echo_identity_changed(before, after) and not echo_panel_changed(before, after):
                        publish(Update("右侧暂未识别", clear=True, game=game, analyzing=True, left_only=left))
                        stop.wait(WATCH_INTERVAL)
                        continue
                publish(Update(PARTIAL_ECHO, clear=True, game=game, analyzing=True))
                stop.wait(WATCH_INTERVAL)
                continue
            publish(Update("请打开声骸详情、强化或唤取页面", clear=True))
            stop.wait(SEARCH_INTERVAL)
            continue

        # Check the newest pixels before publishing. OCR can finish after the
        # user has already moved to another Echo or closed the game panel.
        latest = take_frame()
        if latest is None or latest[1] != game:
            reader.equipped_names = equipped_names
            reader.reset_layouts()
            continue
        latest_signature = echo_panel_signature(latest[0], echo)
        # A tooltip may open while reading the last unobscured frame.
        if signature.tuning is not None and material_preview(signature, latest_signature):
            latest_signature = signature
        if (echo_identity_changed(signature, latest_signature)
                or (echo.anchors[0].left > .5 and comparison_icons_visible(latest[0]) !=
                    (echo.comparison_left is not None or echo.comparison_pending))):
            reader.equipped_names = equipped_names
            reader.reset_layouts()
            start_switch(game, keep_left=previous is not None and previous.keep_left)
            if latest_signature.card is not None:
                settling = game, latest_signature
                stop.wait(CARD_SETTLE_INTERVAL)
            continue
        pixels_changed = echo_panel_changed(signature, latest_signature)
        values = _echo_values(echo)
        if (scored is not None and not review_status(scored.echo)
                and values == _echo_values(scored.echo)):
            # Geometry and pixels may jitter while the stat values stay equal.
            # Keep the displayed result and compare from the frame OCR used
            # when a newer frame might already show different values.
            if any(abs(old.left - new.left) > 0.012 or abs(old.center_y - new.center_y) > 0.012
                   for old, new in zip(scored.echo.anchors, echo.anchors)):
                scored = replace(scored, echo=echo)
            scored_signature = echo_panel_signature(image if pixels_changed else latest[0], scored.echo)
            pending = None
            missed = 0
            publish(scored)
            stop.wait(WATCH_INTERVAL)
            continue
        if pixels_changed:
            # A repeated cached read of a frame already overtaken by another one
            # cannot confirm it. Drop it even if the selected card stayed put.
            reader.equipped_names = equipped_names
            start_switch(game)
            stop.wait(.04)
            continue
        echo = provisional(echo)
        if scored is not None and not review_status(echo) and not review_status(scored.echo):
            if pending is None or pending[0] != values or echo_identity_changed(pending[1], signature):
                pending = values, signature
                reader.equipped_names = equipped_names
                if scored is not None:
                    missed += 1
                    if missed >= OCCLUSION_GRACE_FRAMES:
                        publish(Update(PARTIAL_ECHO, clear=True, game=game, analyzing=True))
                stop.wait(.04)
                continue
        retry_review_at = None
        preview_rechecked = False
        retried_review = False
        if review_status(echo) == CHECKING:
            review = Review(echo, image)
        scored = Update(_status(echo), echo, game=game)
        scored_signature = latest_signature
        prefer_tuning = echo.anchors[0].left < 0.5
        pending = None
        missed = 0
        # Cover short and medium dwell times after an observed switch.
        # The budget is finite and expires back to normal idle polling.
        quick_probes = 40 if retry_transition and BURST_ENABLED else 0
        retry_transition = False
        publish(scored)
        stop.wait(.02 if review or quick_probes else WATCH_INTERVAL)
