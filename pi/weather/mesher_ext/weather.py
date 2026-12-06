"""Mesher extension: `!weather` over the mesh.

Installed by pi/weather/install.sh into Mesher's home (/var/lib/mesher/extensions/weather.py)
and enabled in [extensions] enabled. Reads the digest basestation_weather.py leaves under
<root>/latest/ and manages membership of the weather group it posts to.

    !weather       the latest digest and how old it is
    !weather on    join the weather group (digest 3 times a day, when it changes)
    !weather off   leave it
"""
from __future__ import annotations

import json
import os
import time

from mesher.extensions.base import Extension as Base

ROOT = "/srv/local/weather"
GROUP = "weather"
STALE_HOURS = 12  # three runs a day: anything older means the uplink has been down


def age_text(seconds: float) -> str:
    minutes = max(0, int(seconds // 60))
    if minutes < 60:
        return f"{minutes} min"
    hours = minutes // 60
    return f"{hours} h" if hours < 48 else f"{hours // 24} days"


class Extension(Base):
    name = "weather"
    description = "!weather: the latest forecast digest, and on/off for the weather group"

    def setup(self, ctx):
        self.ctx = ctx
        self.root = str(ctx.cfg.get("weather.root") or ROOT)
        self.group = str(ctx.cfg.get("weather.group") or GROUP)

    def latest(self) -> tuple[str, float] | None:
        """(digest, unix time of the run) or None when nothing was downloaded yet."""
        run = os.path.join(self.root, "latest")
        try:
            with open(os.path.join(run, "digest.txt"), encoding="utf-8") as fh:
                digest = fh.read().strip()
        except OSError:
            return None
        if not digest:
            return None
        when = None
        try:
            with open(os.path.join(run, "weather.json"), encoding="utf-8") as fh:
                stamp = json.load(fh).get("time")
            if stamp:
                from datetime import datetime
                when = datetime.fromisoformat(stamp).timestamp()
        except (OSError, ValueError, TypeError, AttributeError):
            pass
        if when is None:
            when = os.path.getmtime(os.path.join(run, "digest.txt"))
        return digest, when

    def ensure_group(self) -> dict:
        store = self.ctx.store
        g = store.get_group(self.group)
        if g is None:
            g = store.create_group(self.group, "Weather", "Weather digest three times a day from the BaseStation node",
                                   open=True, post_policy="admins")
        return g

    def commands(self, dispatcher):
        p = dispatcher.prefix

        def weather(c):
            arg = (c.argv[0].lower() if c.argv else "")
            store = self.ctx.store
            if arg in ("on", "join", "subscribe"):
                self.ensure_group()
                if store.get_member(self.group, c.sender) is not None:
                    return f"You already get the weather digest. {p}weather off to stop."
                store.add_member(self.group, c.sender)
                return f"Subscribed: the weather digest comes 3 times a day when the forecast changes. {p}weather off to stop."
            if arg in ("off", "leave", "unsubscribe", "stop"):
                if store.remove_member(self.group, c.sender):
                    return f"Unsubscribed from the weather digest. {p}weather on to come back."
                return f"You were not subscribed. {p}weather on to get it."
            if arg:
                return f"Usage: {p}weather, {p}weather on, {p}weather off"
            got = self.latest()
            if got is None:
                return "No weather downloaded yet."
            digest, when = got
            age = time.time() - when
            note = f" (stale, {age_text(age)} old: no uplink)" if age > STALE_HOURS * 3600 else f" ({age_text(age)} ago)"
            subscribed = store.get_member(self.group, c.sender) is not None
            return digest + note + ("" if subscribed else f" {p}weather on for 3 a day.")

        dispatcher.register("weather", weather, "!weather [on|off]", "Latest weather digest; on/off subscribes you")
