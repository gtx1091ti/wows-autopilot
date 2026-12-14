"""Read the current session's active display adapter. No windows or input calls.

Keep device paths and instance identifiers in memory. Query both sides of the
monitor -> display adapter relationship. An inconclusive result is not a pass.
"""
import ctypes as c
from ctypes import wintypes as w
import json
import os
from pathlib import PureWindowsPath
from uuid import UUID
import re


def assess(data):
    if not data.get("stable") or data.get("monitor_parent_matches_adapter") is not True:
        return "inconclusive"
    if data.get("native_rdp") or data.get("inf", "").lower() == "rdpidd.inf":
        return "native_rdp_do_not_repeat"
    if not data.get("remote") or data.get("console"):
        return "console_or_unverified_session"
    if not data.get("inf"):
        return "inconclusive"
    if data["target_flags"] & 2 or not data["target_flags"] & 4:
        return "remote_no_valid_display_ids"
    return "remote_changed_review_required"


class Key(c.Structure):
    _fields_ = [("guid", c.c_ubyte * 16), ("pid", c.c_uint32)]

    def __init__(self, guid, pid):
        super().__init__((c.c_ubyte * 16).from_buffer_copy(UUID(guid).bytes_le), pid)


class ActiveBinding:
    def __init__(self):
        if os.name != "nt":
            raise OSError("Requires Windows")
        self.user = c.WinDLL("user32")
        self.cm = c.WinDLL("cfgmgr32")
        self.kernel = c.WinDLL("kernel32")
        self.kernel.WTSGetActiveConsoleSessionId.restype = w.DWORD
        self.session = w.DWORD()
        if not self.kernel.ProcessIdToSessionId(os.getpid(), c.byref(self.session)):
            raise OSError("Cannot establish the current session")

    @staticmethod
    def checked(status, operation):
        if status != 0:
            raise OSError(f"{operation} returned {status}")

    def property(self, dev, key, interface=False):
        value = c.create_unicode_buffer(4096)
        size, kind = w.DWORD(c.sizeof(value)), w.DWORD()
        fn = (self.cm.CM_Get_Device_Interface_PropertyW if interface
              else self.cm.CM_Get_DevNode_PropertyW)
        self.checked(fn(dev, c.byref(key), c.byref(kind), value, c.byref(size), 0),
                     "Get device property " + str(key.pid))
        if kind.value != 0x12 or not value.value:
            raise ValueError("Missing string property")
        return value.value

    def node(self, path):
        iid = self.property(path, Key("78c34fc8-104a-4aca-9ea4-524d52996e57", 256), True)
        node = w.DWORD()
        self.checked(self.cm.CM_Locate_DevNodeW(c.byref(node), iid, 0), "Locate display node")
        return node

    def read(self):
        # QDC_ONLY_ACTIVE_PATHS, without virtual mode flags. Legacy sizes in bytes.
        n, m = w.DWORD(), w.DWORD()
        self.checked(self.user.GetDisplayConfigBufferSizes(2, c.byref(n), c.byref(m)), "Get sizes")
        if not 1 <= n.value <= 256 or not 1 <= m.value <= 1024:
            raise ValueError("Unexpected display topology size")
        paths = c.create_string_buffer(72 * n.value)
        modes = c.create_string_buffer(64 * m.value)
        self.checked(self.user.QueryDisplayConfig(2, c.byref(n), paths, c.byref(m), modes, None),
                     "Active display paths")
        if n.value != 1:
            raise ValueError("Requires exactly one active path in the sampled session")
        if not int.from_bytes(paths.raw[60:64], "little") or not (paths.raw[68] & 1):
            raise ValueError("No active available target")

        def get(kind, size, offset):
            # DISPLAYCONFIG_DEVICE_INFO_HEADER with the target adapter LUID.
            data = c.create_string_buffer(size)
            data[0:4] = kind.to_bytes(4, "little")
            data[4:8] = size.to_bytes(4, "little")
            data[8:16] = paths.raw[offset:offset + 8]
            if kind != 4:
                data[16:20] = paths.raw[offset + 8:offset + 12]
            self.checked(self.user.DisplayConfigGetDeviceInfo(data), f"Display property {kind}")
            return data.raw

        def string(raw):
            return raw.decode("utf-16-le").split("\0", 1)[0]

        gdi = string(get(1, 84, 0)[20:])
        target = get(2, 420, 20)
        flags = int.from_bytes(target[20:24], "little")
        adapter_path = string(get(4, 276, 20)[20:])
        monitor_path = string(target[164:])
        if not (re.fullmatch(r"\\\\\.\\DISPLAY\d+", gdi) and monitor_path and adapter_path):
            raise ValueError("Missing active device reference")
        adapter, monitor = self.node(adapter_path), self.node(monitor_path)
        parent = w.DWORD()
        self.checked(self.cm.CM_Get_Parent(c.byref(parent), monitor, 0), "Monitor parent")
        def driver_property(pid):
            return self.property(adapter, Key("a8b865dd-2e3d-4094-ad97-e593a70c75d6", pid))
        inf = PureWindowsPath(driver_property(5)).name.lower()
        match = driver_property(8).casefold()
        console = self.kernel.WTSGetActiveConsoleSessionId()
        if console == 0xffffffff:
            raise ValueError("Console is in transition")
        data = dict(session=self.session.value, console=self.session.value == console,
                    remote=bool(self.user.GetSystemMetrics(0x1000)), source=gdi,
                    target_flags=flags, friendly_name=bool(string(target[36:164])),
                    monitor_parent_matches_adapter=parent.value == adapter.value,
                    native_rdp="rdpidd_indirectdisplay" in match, inf=inf,
                    driver_version=driver_property(3))
        return data, (monitor_path, adapter_path, paths.raw[:72])

    def snapshot(self):
        first = self.read()
        data, binding = self.read()
        data["stable"] = first == (data, binding)
        data["status"] = assess(data)
        return data


if __name__ == "__main__":
    try:
        result = ActiveBinding().snapshot()
    except (OSError, ValueError) as error:
        result = {"status": "inconclusive", "reason": str(error)}
    print(json.dumps(result, indent=2))
