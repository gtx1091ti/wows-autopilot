"""One launch's queue boundary, shared by the daemon, menu and battle worker.

Each attempt gets a fresh Windows mapping backed by memory. The menu publishes
the time of the successful join transport, never just the reservation. The
daemon owns the physical hotkey from then on, including while there is no
HUD. Only edge counts cross this boundary. They grant no gameplay inputs.
"""
import mmap
import os
import re
import struct
import time


ENV = 'WOWS_DUTY_HANDOFF'
_SIGNATURE = b'APQ1'
_SIZE = 16


class DutyHandoff:
    def __init__(self, name, mapping):
        self.name = name
        self.data = mapping

    @staticmethod
    def _open(name):
        return mmap.mmap(-1, _SIZE, tagname='Local\\WoWSAutopilot-join-' + name)

    @classmethod
    def create(cls):
        name = os.urandom(16).hex()
        mapping = cls._open(name)
        mapping[:4] = _SIGNATURE
        return cls(name, mapping)

    @classmethod
    def attached(cls):
        name = os.environ.get(ENV)
        if not name or os.environ.get('WOWS_AUTO_TASK') != '1':
            return None
        if not re.fullmatch('[0-9a-f]{32}', name):
            raise ValueError('invalid duty handoff')
        mapping = cls._open(name)
        if mapping[:4] != _SIGNATURE:
            mapping.close()
            raise RuntimeError('duty owner no longer present')
        return cls(name, mapping)

    @property
    def submitted(self):
        return struct.unpack_from('<d', self.data, 8)[0] if self.data[4] else None

    def mark_submitted(self):
        if not self.data[4]:
            struct.pack_into('<d', self.data, 8, time.monotonic())
            self.data[4] = 1

    @property
    def edges(self):
        return self.data[5]

    def toggle(self):
        # Single writer, one byte is atomic. A held key never repeats.
        if self.data[4]:
            self.data[5] = (self.edges + 1) % 256

    @property
    def reactivating(self):
        return self.data[6]==1

    def set_reactivating(self, active):
        # A short-lived ownership marker, independent of both the submitted
        # edge and the takeover key. It cannot enable inputs.
        self.data[6]=int(bool(active))

    @property
    def requested_manual(self):
        # The daemon alone writes hotkey edges, the HUD alone writes its
        # badge parity. The very first edge may precede any HUD by a minute.
        return self.submitted is not None and bool((self.edges ^ self.data[7]) & 1)

    @property
    def badge_parity(self):
        return bool(self.data[7])

    def badge_toggle(self):
        if self.data[4]:
            self.data[7]^=1

    def close(self):
        self.data.close()
