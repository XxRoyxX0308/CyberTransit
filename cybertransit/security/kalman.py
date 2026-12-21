"""Physics anomaly detection with a Kalman filter.

Each bus is tracked by a 2-D constant-velocity Kalman filter in a local
east/north metric frame. For every new report the filter predicts where the bus
should be, then measures how far the report is from that prediction relative to the
predicted uncertainty -- the normalised innovation squared (NIS), which follows a
chi-square distribution with 2 degrees of freedom.

A report whose Mahalanobis distance ``sqrt(NIS)`` exceeds the gate (in sigmas) is
rejected as physically implausible and is NOT fed to the filter, so an attacker
cannot slowly "teach" the tracker a bogus trajectory. This catches jumps that slip
past the raw speed cap and the geofence (e.g. a lateral hop that is under 90 km/h
but far outside the tracked motion's uncertainty).

State: [e, n, ve, vn];  measurement: [e, n].
"""

from __future__ import annotations

import threading

import numpy as np

from ..geo import Point, _local_xy

H = np.array([[1.0, 0, 0, 0], [0, 1.0, 0, 0]])


class BusKalman:
    def __init__(self, pos_en: tuple[float, float], t: float, r_std: float, q_accel: float):
        e, n = pos_en
        self.x = np.array([e, n, 0.0, 0.0])
        # large initial velocity uncertainty so early reports are not over-gated
        self.P = np.diag([r_std**2, r_std**2, 30.0**2, 30.0**2])
        self.t = t
        self.R = np.eye(2) * r_std**2
        self.q_accel = q_accel

    @staticmethod
    def _F(dt: float) -> np.ndarray:
        return np.array(
            [[1, 0, dt, 0], [0, 1, 0, dt], [0, 0, 1, 0], [0, 0, 0, 1]], dtype=float
        )

    def _Q(self, dt: float) -> np.ndarray:
        q = self.q_accel**2
        dt2, dt3, dt4 = dt * dt, dt**3, dt**4
        return q * np.array(
            [
                [dt4 / 4, 0, dt3 / 2, 0],
                [0, dt4 / 4, 0, dt3 / 2],
                [dt3 / 2, 0, dt2, 0],
                [0, dt3 / 2, 0, dt2],
            ]
        )

    def nis(self, pos_en: tuple[float, float], t: float, extra_std: float = 0.0) -> float:
        """Normalised innovation squared for a candidate measurement.

        ``extra_std`` (metres) widens the measurement noise when the time of the fix
        is itself uncertain.
        """
        dt = max(1e-3, t - self.t)
        F = self._F(dt)
        x_pred = F @ self.x
        P_pred = F @ self.P @ F.T + self._Q(dt)
        z = np.array(pos_en)
        y = z - H @ x_pred
        S = H @ P_pred @ H.T + self.R + np.eye(2) * extra_std**2
        return float(y.T @ np.linalg.inv(S) @ y)

    def update(self, pos_en: tuple[float, float], t: float, extra_std: float = 0.0) -> None:
        dt = max(1e-3, t - self.t)
        F = self._F(dt)
        x_pred = F @ self.x
        P_pred = F @ self.P @ F.T + self._Q(dt)
        z = np.array(pos_en)
        y = z - H @ x_pred
        S = H @ P_pred @ H.T + self.R + np.eye(2) * extra_std**2
        K = P_pred @ H.T @ np.linalg.inv(S)
        self.x = x_pred + K @ y
        self.P = (np.eye(4) - K @ H) @ P_pred
        self.t = t


class KalmanBank:
    def __init__(
        self,
        origin: Point,
        r_std: float = 6.0,
        q_accel: float = 0.5,
        gate_sigma: float = 4.0,
    ):
        self.origin = origin
        self.r_std = r_std
        self.q_accel = q_accel
        self.gate_nis = gate_sigma**2
        self._filters: dict[str, BusKalman] = {}
        self._lock = threading.Lock()

    def _to_en(self, lat: float, lon: float) -> tuple[float, float]:
        return _local_xy((lat, lon), self.origin)

    def check(self, payload: dict, now: float, extra_std: float = 0.0) -> tuple[bool, str]:
        en = self._to_en(payload["lat"], payload["lon"])
        with self._lock:
            flt = self._filters.get(payload["bus_id"])
        if flt is None:
            return True, "ok"  # first report: nothing to predict from
        nis = flt.nis(en, now, extra_std)
        if nis > self.gate_nis:
            return False, f"physics_anomaly(sigma={nis ** 0.5:.1f})"
        return True, "ok"

    def commit(self, payload: dict, now: float, extra_std: float = 0.0) -> None:
        en = self._to_en(payload["lat"], payload["lon"])
        with self._lock:
            flt = self._filters.get(payload["bus_id"])
            if flt is None:
                self._filters[payload["bus_id"]] = BusKalman(
                    en, now, self.r_std, self.q_accel
                )
            else:
                flt.update(en, now, extra_std)

    def last_time(self, bus_id: str) -> float | None:
        with self._lock:
            flt = self._filters.get(bus_id)
        return None if flt is None else flt.t

    def reset(self) -> None:
        with self._lock:
            self._filters.clear()
