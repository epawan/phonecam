"""FramePump: keeps the output fed.  live frame | hold (repeat last) | card.

Backend-agnostic: it only calls output.push(frame) and card_fn(text) -> frame.
Lock order (whole daemon): Supervisor.lock -> FramePump.lock.  The pump never calls back into the supervisor.
"""
import threading
import time

HOLD_AFTER_S = 0.25
CARD_AFTER_S = 3.0
HOLD_INTERVAL_S = 0.1
CARD_INTERVAL_S = 0.2
TICK_S = 0.05

LIVE, HOLD, CARD = "live", "hold", "card"
# source hints from the supervisor
UP, FAILOVER, WAITING, STOPPED = "up", "failover", "waiting", "stopped_source"


class FramePump:
    def __init__(self, output, card_fn, clock=time.monotonic):
        self.output, self.card_fn, self.clock = output, card_fn, clock
        self.lock = threading.Lock()
        self.gen = 0
        self.last = None
        self.last_live_t = None
        self.last_push_t = 0.0
        self.mode = CARD
        self.card_text = "Starting…"
        self.hint = UP
        self.paused = False
        self.pushes = {LIVE: 0, HOLD: 0, CARD: 0}
        self._stop = threading.Event()
        self._thread = None

    # -- control (supervisor side) --
    def set_gen(self, gen):
        with self.lock:
            self.gen = gen

    def set_hint(self, hint, card_text=None):
        with self.lock:
            self.hint = hint
            if card_text:
                self.card_text = card_text

    def set_output(self, output):
        with self.lock:
            self.output = output

    def set_paused(self, paused):
        with self.lock:
            if paused == self.paused:
                return
            self.paused = paused
            if paused:
                self.last = None                 # privacy: the last frame is never shown again
                self._push_card("Paused", self.clock())
            else:
                self.last_live_t = None

    # -- frames (decoder side) --
    def on_live(self, frame, gen):
        with self.lock:
            if gen != self.gen or self.paused:
                return False
            now = self.clock()
            self.last = frame
            self.last_live_t = now
            self.mode = LIVE
            self._push(frame, now, LIVE)
            return True

    # -- timer --
    def _push(self, frame, now, mode):
        self.last_push_t = now
        self.pushes[mode] += 1
        try:
            self.output.push(frame)
        except Exception:        # noqa: BLE001 - output errors are found by the supervisor via the bus
            pass

    def _push_card(self, text, now):
        self.mode = CARD
        self.card_shown = text
        self._push(self.card_fn(text), now, CARD)

    def tick(self, now=None):
        with self.lock:
            now = self.clock() if now is None else now
            age = now - self.last_push_t
            if self.paused:
                if age >= CARD_INTERVAL_S:
                    self._push_card("Paused", now)
                return self.mode
            since_live = float("inf") if self.last_live_t is None else now - self.last_live_t
            if self.hint in (WAITING, STOPPED) or since_live > CARD_AFTER_S or self.last is None:
                if age >= CARD_INTERVAL_S:
                    text = "Waiting for phone…" if self.hint in (WAITING, STOPPED) else self.card_text
                    self._push_card(text, now)
                elif self.mode != CARD:
                    self.mode = CARD
                return self.mode
            if since_live > HOLD_AFTER_S:
                if age >= HOLD_INTERVAL_S:
                    self.mode = HOLD
                    self._push(self.last, now, HOLD)
                self.mode = HOLD
            return self.mode

    @property
    def frame_source(self):
        return self.mode

    @property
    def card(self):
        if self.mode != CARD:
            return None
        return "Paused" if self.paused else ("Waiting for phone…" if self.hint in (WAITING, STOPPED) else self.card_text)

    def start(self):
        self._thread = threading.Thread(target=self._run, daemon=True, name="pump")
        self._thread.start()

    def _run(self):
        while not self._stop.wait(TICK_S):
            self.tick()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=1)
