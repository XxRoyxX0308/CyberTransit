"""The whole device without its hardware: messages, button events and LED levels.

``main.py`` connects it to USB and pins; the simulator and tests drive it directly.

Protocol: one JSON object per line, in both directions.

    -> {"op":"hello","id":1,"epoch_ms":...,"new":true}   sets the clock (once per boot);
                                                        new = forget the buses
    <- {"id":1,"build":"...","defended":true}
    -> {"op":"packet","id":2,"h":[token,ts,nonce,sig],"body":"<base64>"}
    <- {"id":2,"status":401,"reason":"replayed_nonce"}
    <- {"ev":"mode","defended":false}   button, short press
    <- {"ev":"reset"}                   button, held 2 s

The body travels as base64 because the signature covers its exact bytes.
"""

import binascii
import json

from ct_gateway import Gateway
from ct_panel import Alert, Button


class Device:
    def __init__(self, token, secret, route, limits, build):
        self.build = build
        self.gateway = Gateway(token, secret, route, limits)
        self.alert = Alert()
        self.button = Button()

    def handle_line(self, line, now):
        """The reply to one message, or None if it is not a message at all."""
        try:
            msg = json.loads(line)
        except (ValueError, TypeError):
            return None
        if not isinstance(msg, dict):
            return None
        op, msg_id = msg.get("op"), msg.get("id")
        if op == "hello" and isinstance(msg.get("epoch_ms"), int):
            self.gateway.set_clock(msg["epoch_ms"], now)
            if msg.get("new"):
                self.gateway.reset()
            return {"id": msg_id, "build": self.build, "defended": self.gateway.defended}
        if op == "packet":
            status, reason = self._packet(msg, now)
            return {"id": msg_id, "status": status, "reason": reason}
        return {"id": msg_id, "error": "bad_message"}

    def _packet(self, msg, now):
        headers = msg.get("h")
        if (
            not isinstance(headers, list)
            or len(headers) != 4
            or not all(isinstance(h, str) for h in headers)
        ):
            status, reason = 400, "bad_message"
        else:
            try:
                body = binascii.a2b_base64(msg.get("body"))
            except (ValueError, TypeError):
                body = b""
            status, reason = self.gateway.check(body, headers, now)
        if status < 400:
            self.alert.accepted(now)
        else:
            self.alert.blocked(status, now)
        return status, reason

    def poll_button(self, pressed, now):
        """An event to send to the PC, or None."""
        press = self.button.poll(pressed, now)
        if press == "short":
            self.gateway.defended = not self.gateway.defended
            self.alert.clear()
            return {"ev": "mode", "defended": self.gateway.defended}
        if press == "long":
            self.gateway.reset()
            self.alert.clear()
            return {"ev": "reset"}
        return None
