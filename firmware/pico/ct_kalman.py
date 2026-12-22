"""Physics check: a Kalman filter that predicts where each bus should be.

The same constant-velocity filter as ``security/kalman.py``, without numpy. East and
north never influence each other there and share the same noise, so the 4x4 matrices
split into two identical 2x2 ones: one covariance (p, c, v) serves both axes.
"""

START_SPEED_STD = 30.0  # m/s; wide, so early reports are not over-gated


class Kalman:
    def __init__(self, x, y, r_std, q_accel):
        self.r_var = r_std * r_std
        self.q_var = q_accel * q_accel
        self.x, self.y = x, y
        self.vx = self.vy = 0.0
        self.p = self.r_var  # position variance
        self.c = 0.0  # position-speed covariance
        self.v = START_SPEED_STD * START_SPEED_STD  # speed variance

    def innovate(self, x, y, dt, spread_m):
        """Compare a fix ``dt`` seconds later with the prediction.

        Returns ``(nis, step)``: the squared distance in sigmas, and what ``update``
        needs. ``spread_m`` is extra position noise from uncertain timing.
        """
        dt = max(dt, 0.001)
        q = self.q_var * dt * dt
        p = self.p + 2 * dt * self.c + dt * dt * self.v + q * dt * dt / 4
        c = self.c + dt * self.v + q * dt / 2
        v = self.v + q
        px, py = self.x + dt * self.vx, self.y + dt * self.vy
        ex, ey = x - px, y - py
        noise = self.r_var + spread_m * spread_m
        s = p + noise
        return (ex * ex + ey * ey) / s, (px, py, ex, ey, p, c, v, noise, s)

    def update(self, step):
        px, py, ex, ey, p, c, v, noise, s = step
        gain, speed_gain = p / s, c / s
        self.x, self.y = px + gain * ex, py + gain * ey
        self.vx += speed_gain * ex
        self.vy += speed_gain * ey
        # noise / s is 1 - gain, without the rounding loss when gain is close to 1
        self.p, self.c, self.v = p * noise / s, c * noise / s, v - speed_gain * c
