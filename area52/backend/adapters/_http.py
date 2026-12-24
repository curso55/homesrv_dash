"""Shared bits for adapters: JSON GET, required config, login backoff."""
import time


class MissingConfig(Exception):
    """A required area52.env key is empty or absent (message = key name, never a value)."""


class LoginFailed(Exception):
    pass


class LoginBackoff(Exception):
    """A recent login failed; refusing to retry until the cooldown ends (avoids account lockouts/IP bans)."""


async def get_json(client, url, **kw):
    r = await client.get(url, **kw)
    r.raise_for_status()
    return r.json()


def need(env, name):
    value = env.get(name, "")
    if not value:
        raise MissingConfig(name)
    return value


class LoginGate:
    def __init__(self, cooldown=900, clock=time.monotonic):
        self.cooldown = cooldown
        self.clock = clock
        self.until = 0.0

    def check(self):
        if self.clock() < self.until:
            raise LoginBackoff()

    def failed(self):
        self.until = self.clock() + self.cooldown

    def ok(self):
        self.until = 0.0
