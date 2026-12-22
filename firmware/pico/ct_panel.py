"""LED patterns and button handling, as state machines that never sleep.

Sleeping to blink would stop the board from reading packets, so each call gets the
current time in milliseconds and works out what the LED should show right now.
"""

HOLD_MS = 3000  # how long an alarm stays up after the last blocked packet
BLIP_MS = 40
FLASH_ON_MS = 120
FLASH_MS = 300  # one flash including the gap after it
PAUSE_MS = 500
FAST_MS = 60

# kind -> (priority, flashes per group; 0 means continuous fast flashing)
ALARMS = {"auth": (1, 2), "data": (2, 3), "flood": (3, 0)}


def alarm_kind(status):
    if status == 401:
        return "auth"
    if status == 429:
        return "flood"
    return "data"


class Alert:
    """The external LED."""

    def __init__(self):
        self.clear()

    def clear(self):
        self.kind = None
        self._start = 0
        self._until = 0
        self._blip_until = 0

    def accepted(self, now):
        self._blip_until = now + BLIP_MS

    def blocked(self, status, now):
        kind = alarm_kind(status)
        if self.kind and now < self._until:
            if ALARMS[kind][0] < ALARMS[self.kind][0]:
                return  # the more serious alarm stays up
            if kind == self.kind:
                self._until = now + HOLD_MS  # extend without restarting the pattern
                return
        self.kind = kind
        self._start = now
        self._until = now + HOLD_MS

    def level(self, now):
        if self.kind and now >= self._until:
            self.kind = None
        if not self.kind:
            return 1 if now < self._blip_until else 0
        flashes = ALARMS[self.kind][1]
        t = now - self._start
        if flashes == 0:
            return 1 if (t // FAST_MS) % 2 == 0 else 0
        t %= flashes * FLASH_MS + PAUSE_MS
        return 1 if t < flashes * FLASH_MS and t % FLASH_MS < FLASH_ON_MS else 0


class Button:
    """Debounced button: ``short`` on release, ``long`` once held for 2 s."""

    DEBOUNCE_MS = 30
    LONG_MS = 2000

    def __init__(self):
        self._raw = False
        self._raw_since = 0
        self._down = False
        self._down_since = 0
        self._long_sent = False

    def poll(self, pressed, now):
        if pressed != self._raw:
            self._raw = pressed
            self._raw_since = now
        if self._raw != self._down and now - self._raw_since >= self.DEBOUNCE_MS:
            self._down = self._raw
            if self._down:
                self._down_since = now
                self._long_sent = False
            elif not self._long_sent:
                return "short"
        if self._down and not self._long_sent and now - self._down_since >= self.LONG_MS:
            self._long_sent = True
            return "long"
        return None
