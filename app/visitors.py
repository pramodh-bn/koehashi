"""Whose conversation it is.

    Shared    one conversation for everyone who can open the server
    Separate  one for each browser, so that strangers do not meet

A browser is known by a random cookie that only this server can make. Both pages
of a conversation must then be open in the same browser.
"""

import hashlib
import hmac
import re
import secrets
import threading
import time

from .conversation import Refused

COOKIE = "koehashi_visitor"
IDLE_SECONDS = 30 * 60  # an open page asks for news all the time, so this means closed pages
MAX_CONVERSATIONS = 200


class Shared:
    def __init__(self, conversation):
        self._conversation = conversation

    def new_cookie(self, _cookies):
        return None

    def find(self, _cookies):
        return self._conversation

    claim = find

    def close(self):
        self._conversation.close()


class Separate:
    def __init__(self, make, emit, limit=MAX_CONVERSATIONS, clock=time.monotonic):
        self._make = make  # name -> Conversation
        self._emit = emit
        self._limit = limit
        self._clock = clock
        self._secret = secrets.token_bytes(32)
        self._lock = threading.Lock()
        self._known = {}  # visitor -> [conversation, last used]
        self._made = 0
        self._blank = make("")  # what someone sees who has done nothing yet; nobody can act in it

    def _sign(self, visitor):
        return hmac.new(self._secret, visitor.encode(), hashlib.sha256).hexdigest()

    def _visitor(self, cookies):
        found = re.search(r"(?:^|;\s*)%s=([\w-]{1,64})\.([0-9a-f]{64})(?:;|$)" % COOKIE, cookies or "", re.ASCII)
        return found.group(1) if found and hmac.compare_digest(found.group(2), self._sign(found.group(1))) else None

    def new_cookie(self, cookies):
        """For a browser that has none of ours yet. Nothing is kept for it until it does something."""
        if self._visitor(cookies):
            return None
        visitor = secrets.token_urlsafe(18)
        return "%s=%s.%s; Path=/; HttpOnly; SameSite=Lax" % (COOKIE, visitor, self._sign(visitor))

    def find(self, cookies):
        """The visitor's conversation to look at. Without one, or without a cookie, it is an empty one."""
        with self._lock:
            self._drop_unused()
            return self._use(self._visitor(cookies)) or self._blank

    def claim(self, cookies):
        """The visitor's conversation to act in, made when they first need it."""
        visitor = self._visitor(cookies)
        if not visitor:
            raise Refused(403, "no_visitor", "This page is out of date, or your browser blocks cookies. This server needs one "
                          "cookie to keep your conversation apart from others. Allow it and reload the page.")
        with self._lock:
            self._drop_unused()
            conversation = self._use(visitor)
            if not conversation and len(self._known) < self._limit:
                self._made += 1
                conversation = self._make("visitor-%d" % self._made)
                self._known[visitor] = [conversation, self._clock()]
        if not conversation:
            self._emit("limit.reached", limit="conversations")
            raise Refused(503, "full", "Too many people are using this server right now. Please try again later.")
        return conversation

    def close(self):
        with self._lock:
            conversations = [conversation for conversation, _used in self._known.values()]
        for conversation in conversations:
            conversation.close(0)  # stop them all first, then wait for their uploads to be deleted
        for conversation in conversations:
            conversation.close()

    def _use(self, visitor):
        entry = self._known.get(visitor)
        if not entry:
            return None
        entry[1] = self._clock()
        return entry[0]

    def _drop_unused(self):
        oldest = self._clock() - IDLE_SECONDS
        for visitor in [v for v, (_c, used) in self._known.items() if used < oldest]:
            self._known.pop(visitor)[0].close(0)
