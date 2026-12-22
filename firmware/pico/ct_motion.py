"""Is this a believable bus? Static limits, speed, route matching, and physics.

A port of ``security/plausibility.py``, ``motion.py``, ``mapmatch.py`` and the Kalman
step of ``pipeline.py``; those explain the reasoning. Differences:

* Positions become metres from the start of the route as soon as they arrive.
  MicroPython floats are single precision, about 0.4 m at Taipei's longitude, but
  subtracting two nearby coordinates loses nothing further.
* At most ``max_buses`` are tracked. A bus is forgotten only once it has been silent
  for ``bus_timeout_ms``; if none has, new bus IDs are refused.
"""

import math

from ct_kalman import Kalman

EARTH_RADIUS_M = 6371000.0
SAME_FIX_M = 0.5
MIN_GAP_S = 0.2
MIN_SPEED_FOR_RATIO = 5.0


class _Track:
    def __init__(self, x, y, now, silence_ms, kalman):
        self.x = x
        self.y = y
        self.first_seen = now
        self.last_seen = now
        self.silence_ms = silence_ms
        self.kalman = kalman
        self.lies = (0.0, 0.0)  # (claims too slow, claims too fast)


class MotionChecker:
    def __init__(self, route, limits):
        self.limits = limits
        self.lat0, self.lon0 = route[0]
        self.m_per_lat = math.radians(1) * EARTH_RADIUS_M
        self.m_per_lon = self.m_per_lat * math.cos(math.radians(self.lat0))
        points = [self._to_xy(lat, lon) for lat, lon in route]
        self._segments = [
            (ax, ay, bx - ax, by - ay, (bx - ax) ** 2 + (by - ay) ** 2)
            for (ax, ay), (bx, by) in zip(points, points[1:])
        ]
        self._tracks = {}

    def reset(self):
        self._tracks.clear()

    def _to_xy(self, lat, lon):
        return (lon - self.lon0) * self.m_per_lon, (lat - self.lat0) * self.m_per_lat

    def check(self, p, now):
        """``(status, reason)``; an accepted report becomes the bus's new reference."""
        reason = self._check_static(p)
        if reason:
            return 422, reason

        bus_id, speed = p["bus_id"], p["speed_kmh"]
        x, y = self._to_xy(p["lat"], p["lon"])
        track = self._tracks.get(bus_id)
        dist = 0.0
        lies = step = None
        if track is not None:
            dist = math.sqrt((x - track.x) ** 2 + (y - track.y) ** 2)
            dt_min = (now - track.last_seen) / 1000
            dt_max = (now - track.first_seen + track.silence_ms) / 1000
            if dist > SAME_FIX_M and dt_max > MIN_GAP_S:
                implied = dist / dt_max * 3.6
                if implied > self.limits["max_speed_kmh"]:
                    return 422, "implied_speed_over_limit({:.0f}kmh)".format(implied)
                if implied >= MIN_SPEED_FOR_RATIO:
                    quickest = dist / max(dt_min, MIN_GAP_S) * 3.6
                    lies = (speed < 0.4 * implied, speed > 2.5 * quickest)
                    reason = self._judge_lies(track, lies, dt_max)
                    if reason:
                        return 422, "{}(reported={},implied={:.0f})".format(reason, speed, implied)

        off_route = self._distance_to_route(x, y)
        if off_route > self.limits["max_offroute_m"]:
            return 422, "off_route({:.0f}m)".format(off_route)

        if track is None:
            if not self._make_room(now):
                return 429, "bus_table_full"
        elif dist > SAME_FIX_M:
            # Uncertain timing becomes uncertain position at the bus's average speed.
            spread = dist / dt_max * (dt_max - dt_min) if dt_max > 0 else 0.0
            nis, step = track.kalman.innovate(x, y, dt_max, spread)
            if nis > self.limits["gate_sigma"] ** 2:
                return 422, "physics_anomaly(sigma={:.1f})".format(math.sqrt(nis))
        self._commit(bus_id, track, x, y, step, lies, now)
        return 200, "ok"

    def _check_static(self, p):
        if p["status"] not in self.limits["allowed_status"]:
            return "status_not_allowed"
        if p["speed_kmh"] > self.limits["max_speed_kmh"]:
            return "reported_speed_over_limit"
        lat_min, lat_max, lon_min, lon_max = self.limits["geofence"]
        if not (lat_min <= p["lat"] <= lat_max and lon_min <= p["lon"] <= lon_max):
            return "outside_geofence"
        return None

    def _next_scores(self, track, lies):
        limit = self.limits["lie_limit"]
        return tuple(
            min(limit, max(0.0, score + (1.0 if lie else -1.0)))
            for score, lie in zip(track.lies, lies)
        )

    def _judge_lies(self, track, lies, dt_max):
        if not any(lies):
            return None
        limit = self.limits["lie_limit"]
        if dt_max <= self.limits["direct_check_s"]:
            track.lies = tuple(limit if lie else 0.0 for lie in lies)
            return "speed_mismatch"
        scores = self._next_scores(track, lies)
        if any(lie and score >= limit for lie, score in zip(lies, scores)):
            return "speed_lie_trend"
        return None

    def _distance_to_route(self, x, y):
        best = None
        for ax, ay, dx, dy, length_sq in self._segments:
            px, py = x - ax, y - ay
            t = 0.0
            if length_sq:
                t = (px * dx + py * dy) / length_sq
                t = 0.0 if t < 0.0 else 1.0 if t > 1.0 else t
            ex, ey = px - t * dx, py - t * dy
            d = ex * ex + ey * ey
            if best is None or d < best:
                best = d
        return math.sqrt(best)

    def _make_room(self, now):
        if len(self._tracks) < self.limits["max_buses"]:
            return True
        cutoff = now - self.limits["bus_timeout_ms"]
        for bus_id in [b for b, t in self._tracks.items() if t.last_seen < cutoff]:
            del self._tracks[bus_id]
        return len(self._tracks) < self.limits["max_buses"]

    def _commit(self, bus_id, track, x, y, step, lies, now):
        if track is None:
            kalman = Kalman(x, y, self.limits["kalman_r_std"], self.limits["kalman_q_accel"])
            self._tracks[bus_id] = _Track(x, y, now, 0, kalman)
            return
        if lies is not None:
            track.lies = self._next_scores(track, lies)
        if step is None:  # the same fix again
            track.last_seen = now
            return
        track.kalman.update(step)
        quiet = now - track.last_seen - self.limits["nominal_interval_ms"]
        track.silence_ms = min(max(0, quiet), self.limits["max_silence_ms"])
        track.x, track.y = x, y
        track.first_seen = track.last_seen = now
