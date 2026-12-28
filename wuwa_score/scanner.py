"""Background game capture, OCR recovery and live recognition state."""

from dataclasses import dataclass, replace
import logging
import time
from pathlib import Path

from .capture import GameWindow, capture_game
from .convene import ConveneReader, Pulls
from .recognition import Echo

PULL_BALANCES = Path(__file__).resolve().parents[1] / "cache" / "convene-balances.json"
ANALYZING_ECHO = "正在分析新声骸…"
PARTIAL_ECHO = "部分词条暂未识别"
CARD_SETTLE_INTERVAL = 0.08
WATCH_INTERVAL = 0.15
SEARCH_INTERVAL = 0.5
BACKGROUND_INTERVAL = 0.9
OCCLUSION_GRACE_FRAMES = 5


@dataclass(frozen=True)
class Update:
    status: str
    echo: Echo | None = None
    clear: bool = False
    game: GameWindow | None = None
    analyzing: bool = False
    keep_left: bool = False
    pulls: Pulls | None = None


@dataclass(frozen=True)
class GpuStatus:
    available: bool
    active: bool = False


def _watch_interval(stable_since):
    idle = 0 if stable_since is None else time.monotonic() - stable_since
    if idle >= 10:
        return 0.5
    if idle >= 3:
        return 0.3
    return WATCH_INTERVAL


def _echo_values(echo):
    return (echo.cost, echo.equipped_names, echo.context_role_id, echo.comparison_pending,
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


def scan_live(updates, stop, capture=capture_game, *, prefer_gpu=None):
    # Restart with fresh models and no stale signatures after a failed scan.
    delay = 1
    while not stop.is_set():
        started = time.perf_counter()
        try:
            _scan_session(updates, stop, capture, prefer_gpu)
            return
        except Exception:
            if time.perf_counter() - started >= 30:
                delay = 1
            logging.exception("Live scan failed")
            updates.put(Update(f"识别异常，{delay} 秒后自动重试", clear=True))
            stop.wait(delay)
            delay = min(delay * 2, 8)


def _scan_session(updates, stop, capture, prefer_gpu):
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

    def publish(update):
        nonlocal previous
        if update != previous:
            updates.put(update)
            previous = update

    def take_frame():
        try:
            frame = capture()
        except OSError:
            publish(Update("暂时无法截取画面，正在重试"))
            return None
        if frame is None:
            publish(Update("等待鸣潮切到前台"))
        return frame

    def start_switch(game, *, keep_left=False):
        nonlocal scored, pending, missed, retry_transition
        scored = pending = None
        missed = 0
        retry_transition = True
        publish(Update(ANALYZING_ECHO, clear=True, game=game, analyzing=True, keep_left=keep_left))

    if prefer_gpu is not None:
        try:
            from .directml import hardware_devices
            gpu_available = bool(hardware_devices())
        except Exception:
            logging.getLogger(__name__).info("DirectML probe unavailable", exc_info=True)
        updates.put(GpuStatus(gpu_available))

    while not stop.is_set():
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
            previous_since = None
            gpu_active = requested
            if reader is not None:
                if not gpu_active and cpu_model is None:
                    cpu_model = EchoReader().model
                reader.use_model(gpu_model if gpu_active else cpu_model)
            updates.put(GpuStatus(True, active=gpu_active))
        frame = take_frame()
        if frame is None:
            settling = None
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
                                  echo_panel_changed, echo_panel_signature)
                reader = EchoReader(gpu_model) if gpu_active else EchoReader()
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
            previous_bar = convene.stable
            pulls = convene.read(image, reader.model)
            if pulls is not None:
                scored = pending = None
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
                        stop.wait(WATCH_INTERVAL)
                        continue
                    observed = echo_panel_signature(image, scored.echo)
                    if echo_identity_changed(scored_signature, observed):
                        count = observed.left_count
                        keep_left = False
                        if count and count == scored_signature.left_count:
                            keep_left = not echo_panel_changed(
                                replace(scored_signature, stats=scored_signature.stats[-count:]),
                                replace(observed, stats=observed.stats[-count:]))
                        start_switch(game, keep_left=keep_left)
                        if observed.card is not None:
                            settling = game, observed
                            stop.wait(CARD_SETTLE_INTERVAL)
                            continue
                    elif pending is None and not missed and not echo_panel_changed(scored_signature, observed):
                        stable_since = previous_since if previous_since is not None else time.monotonic()
                        publish(scored)
                        stop.wait(_watch_interval(stable_since))
                        continue
            equipped_names = reader.equipped_names
            reference = scored.echo if scored is not None else None
            echo = reader.read(image, prefer_tuning=prefer_tuning, reference=reference)
            signature = echo_panel_signature(image, echo) if echo is not None else None
        except Exception:
            if gpu_active and reader is not None:
                logging.exception("DirectML OCR failed, switching to OpenVINO CPU")
                gpu_active = gpu_available = False
                gpu_model = None
                if cpu_model is None:
                    cpu_model = EchoReader().model
                reader.use_model(cpu_model)
                updates.put(GpuStatus(False))
                continue
            raise

        if reader.roster_seen is True:
            scored = pending = None
            missed = 0
            retry_transition = prefer_tuning = False
            publish(Update("请打开声骸详情、强化或唤取页面", clear=True))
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
                stop.wait(WATCH_INTERVAL)
                continue
            if reader.panel_seen is True:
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
            reader.reset_resonator()
            continue
        latest_signature = echo_panel_signature(latest[0], echo)
        if echo_identity_changed(signature, latest_signature):
            reader.equipped_names = equipped_names
            reader.reset_resonator()
            start_switch(game, keep_left=previous is not None and previous.keep_left)
            if latest_signature.card is not None:
                settling = game, latest_signature
                stop.wait(CARD_SETTLE_INTERVAL)
            continue
        pixels_changed = echo_panel_changed(signature, latest_signature)
        values = _echo_values(echo)
        if scored is not None and values == _echo_values(scored.echo):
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
        if scored is not None or pixels_changed:
            if pending is None or pending[0] != values or echo_identity_changed(pending[1], signature):
                pending = values, signature
                reader.equipped_names = equipped_names
                if scored is not None:
                    missed += 1
                    if missed >= OCCLUSION_GRACE_FRAMES:
                        publish(Update(PARTIAL_ECHO, clear=True, game=game, analyzing=True))
                stop.wait(WATCH_INTERVAL)
                continue
        status = "已识别右侧声骸，左侧暂未识别" if echo.comparison_pending else "已识别当前声骸"
        scored = Update(status, echo, game=game)
        scored_signature = signature if pixels_changed else latest_signature
        prefer_tuning = echo.anchors[0].left < 0.5
        pending = None
        missed = 0
        retry_transition = False
        publish(scored)
        stop.wait(WATCH_INTERVAL)
