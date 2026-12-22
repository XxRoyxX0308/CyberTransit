"""CyberTransit gateway for the Raspberry Pi Pico 2 W (MicroPython).

Wiring: GP15 -> 220-330 ohm -> LED -> GND, and GP14 -> button -> GND.

Ctrl-C over USB still stops this program, which is how new firmware is installed.
Holding the button while plugging in skips it.
"""

import json
import select
import sys
import time

from machine import Pin

from ct_device import Device
from device_config import BUILD, HMAC_SECRET, LIMITS, ROUTE, TOKEN

MAX_LINE = 4096


def run(button, mode_led, alert_led):
    device = Device(TOKEN, HMAC_SECRET, ROUTE, LIMITS, BUILD)
    stdin = sys.stdin.buffer
    poller = select.poll()
    poller.register(sys.stdin, select.POLLIN)

    def send(message):
        if message is not None:
            sys.stdout.write(json.dumps(message) + "\n")

    # ticks_ms() wraps after some days, so uptime is added up from differences.
    uptime = 0
    last_tick = time.ticks_ms()
    line = bytearray()
    too_long = False

    while True:
        tick = time.ticks_ms()
        uptime += time.ticks_diff(tick, last_tick)
        last_tick = tick

        send(device.poll_button(button.value() == 0, uptime))
        mode_led.value(1 if device.gateway.defended else 0)
        alert_led.value(device.alert.level(uptime))

        if not poller.poll(1):
            continue
        # Bounded, so a steady stream cannot starve the button and LEDs.
        for _ in range(256):
            c = stdin.read(1)
            if c == b"\n":
                if not too_long:
                    send(device.handle_line(bytes(line), uptime))
                line = bytearray()
                too_long = False
                break
            if len(line) < MAX_LINE:
                line.extend(c)
            else:
                too_long = True
            if not poller.poll(0):
                break


def main():
    button = Pin(14, Pin.IN, Pin.PULL_UP)
    mode_led = Pin("LED", Pin.OUT, value=0)
    alert_led = Pin(15, Pin.OUT, value=0)
    time.sleep_ms(20)
    if button.value() == 0:
        print("button held at power-up: gateway not started")
        return
    try:
        run(button, mode_led, alert_led)
    finally:
        mode_led.off()
        alert_led.off()


main()
