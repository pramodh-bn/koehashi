"""How many requests one address may make in a minute."""

import collections
import ipaddress
import threading
import time

WINDOW_SECONDS = 60


def address(peer, named=None):
    """Whose request it is: the address that a trusted proxy names, or else the other end of the connection."""
    for text in (named, peer):
        try:
            found = ipaddress.ip_address((text or "").strip())
        except ValueError:
            continue
        if found.version == 6:
            if not found.ipv4_mapped:  # one home or phone has a whole /64 of these
                return str(ipaddress.ip_network((int(found), 64), strict=False).network_address)
            found = found.ipv4_mapped
        return str(found)
    return "unknown"


class RateLimit:
    """One window for everyone, so that old addresses need no cleaning up. Addresses are never written down."""

    def __init__(self, most, clock=time.monotonic):
        self._most = most  # 0 is no limit
        self._clock = clock
        self._lock = threading.Lock()
        self._ends = 0.0
        self._counts = collections.Counter()
        self._told = set()

    def wait(self, who):
        """Counts one request. 0 if it may go on, else the seconds until the next window."""
        if not self._most:
            return 0
        with self._lock:
            now = self._clock()
            if now >= self._ends:
                self._ends = now + WINDOW_SECONDS
                self._counts.clear()
                self._told.clear()
            self._counts[who] += 1
            return 0 if self._counts[who] <= self._most else max(1, round(self._ends - now))

    def is_news(self, who):
        """True once for each address and window, so that a flood of requests is not a flood of events."""
        with self._lock:
            if who in self._told:
                return False
            self._told.add(who)
            return True
