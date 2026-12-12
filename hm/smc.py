"""Talks to the Mac's SMC (the chip that runs the fans and reads the temperature sensors) through
IOKit with ctypes, so no extra install is needed.

Reading works as your user. Changing the fans needs root, so the window runs
`manager.py fan-set ...` through the macOS password prompt (see fans.py).

Keys used (four characters each, as the SMC names them):
  FNum           number of fans
  F<n>Ac/Mn/Mx   fan n: actual, minimum and maximum speed (rpm)
  F<n>Tg         fan n: target speed in manual mode
  F<n>Md         fan n: 0 = automatic, 1 = manual
  Ftst           Apple Silicon: 1 makes macOS's thermal manager hand the fans over (as fan apps do)
  T...           temperature sensors (Tp = CPU, Tg = GPU, TB = battery, TH = SSD, ...)
"""
import ctypes
import ctypes.util
import struct
import sys

SELECTOR = 2            # kSMCHandleYPCEvent
CMD_READ = 5
CMD_WRITE = 6
CMD_KEY_AT = 8
CMD_INFO = 9


class SMCError(Exception):
    pass


class _Vers(ctypes.Structure):
    _fields_ = [("major", ctypes.c_uint8), ("minor", ctypes.c_uint8), ("build", ctypes.c_uint8),
                ("reserved", ctypes.c_uint8), ("release", ctypes.c_uint16)]


class _PLimit(ctypes.Structure):
    _fields_ = [("version", ctypes.c_uint16), ("length", ctypes.c_uint16), ("cpu", ctypes.c_uint32),
                ("gpu", ctypes.c_uint32), ("mem", ctypes.c_uint32)]


class _KeyInfo(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("type", ctypes.c_uint32), ("attributes", ctypes.c_uint8)]


class KeyData(ctypes.Structure):
    """SMCKeyData_t from Apple's AppleSMC interface: 80 bytes."""
    _fields_ = [("key", ctypes.c_uint32), ("vers", _Vers), ("plimit", _PLimit), ("info", _KeyInfo),
                ("result", ctypes.c_uint8), ("status", ctypes.c_uint8), ("data8", ctypes.c_uint8),
                ("data32", ctypes.c_uint32), ("bytes", ctypes.c_uint8 * 32)]


def fourcc(key):
    return struct.unpack(">I", key.encode("ascii"))[0]


def unfourcc(n):
    return struct.pack(">I", n).decode("ascii", "replace")


def decode(kind, raw):
    """Value of an SMC key from its type and bytes."""
    if kind == "flt " and len(raw) >= 4:
        return struct.unpack("<f", raw[:4])[0]
    if kind == "fpe2" and len(raw) >= 2:
        return struct.unpack(">H", raw[:2])[0] / 4.0
    if kind == "sp78" and len(raw) >= 2:
        return struct.unpack(">h", raw[:2])[0] / 256.0
    if kind in ("ui8 ", "flag") and raw:
        return raw[0]
    if kind == "ui16" and len(raw) >= 2:
        return struct.unpack(">H", raw[:2])[0]
    if kind == "ui32" and len(raw) >= 4:
        return struct.unpack(">I", raw[:4])[0]
    return None


def encode(kind, value, size):
    if kind == "flt ":
        return struct.pack("<f", float(value))
    if kind == "fpe2":
        return struct.pack(">H", int(round(float(value) * 4)))
    if kind in ("ui8 ", "flag"):
        return bytes([int(value) & 0xFF])
    if kind == "ui16":
        return struct.pack(">H", int(value))
    if kind == "ui32":
        return struct.pack(">I", int(value))
    raise SMCError("can't write keys of type %r" % kind)


class SMC(object):
    """One connection to AppleSMC. Use as a context manager, or call close()."""

    def __init__(self):
        if sys.platform != "darwin":
            raise SMCError("the SMC is only on Macs")
        iokit = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/IOKit.framework/IOKit")
        libc = ctypes.cdll.LoadLibrary(ctypes.util.find_library("c") or "/usr/lib/libSystem.B.dylib")
        iokit.IOServiceMatching.restype = ctypes.c_void_p
        iokit.IOServiceMatching.argtypes = [ctypes.c_char_p]
        iokit.IOServiceGetMatchingService.restype = ctypes.c_uint32
        iokit.IOServiceGetMatchingService.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
        iokit.IOServiceOpen.restype = ctypes.c_int
        iokit.IOServiceOpen.argtypes = [ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32)]
        iokit.IOServiceClose.argtypes = [ctypes.c_uint32]
        iokit.IOObjectRelease.argtypes = [ctypes.c_uint32]
        iokit.IOConnectCallStructMethod.restype = ctypes.c_int
        iokit.IOConnectCallStructMethod.argtypes = [ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_size_t,
                                                    ctypes.c_void_p, ctypes.POINTER(ctypes.c_size_t)]
        self._io = iokit
        service = iokit.IOServiceGetMatchingService(0, iokit.IOServiceMatching(b"AppleSMC"))
        if not service:
            raise SMCError("AppleSMC not found")
        conn = ctypes.c_uint32(0)
        task = ctypes.c_uint32.in_dll(libc, "mach_task_self_").value
        kr = iokit.IOServiceOpen(service, task, 0, ctypes.byref(conn))
        iokit.IOObjectRelease(service)
        if kr != 0:
            raise SMCError("can't open AppleSMC (IOKit error %#x)" % (kr & 0xFFFFFFFF))
        self.conn = conn.value
        self._info = {}

    def close(self):
        if getattr(self, "conn", 0):
            self._io.IOServiceClose(self.conn)
            self.conn = 0

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    def _call(self, inp):
        out = KeyData()
        n = ctypes.c_size_t(ctypes.sizeof(KeyData))
        kr = self._io.IOConnectCallStructMethod(self.conn, SELECTOR, ctypes.byref(inp), ctypes.sizeof(KeyData),
                                                ctypes.byref(out), ctypes.byref(n))
        if kr != 0:
            raise SMCError("IOKit error %#x%s" % (kr & 0xFFFFFFFF, " (needs root)" if (kr & 0xFFFFFFFF) == 0xE00002C1 else ""))
        if out.result != 0:
            raise SMCError("SMC error %d" % out.result)
        return out

    def info(self, key):
        """(size, type) of a key; SMCError if the Mac doesn't have it."""
        if key not in self._info:
            inp = KeyData()
            inp.key = fourcc(key)
            inp.data8 = CMD_INFO
            out = self._call(inp)
            self._info[key] = (out.info.size, unfourcc(out.info.type))
        return self._info[key]

    def has(self, key):
        try:
            self.info(key)
            return True
        except SMCError:
            return False

    def read_raw(self, key):
        size, kind = self.info(key)
        inp = KeyData()
        inp.key = fourcc(key)
        inp.info.size = size
        inp.data8 = CMD_READ
        out = self._call(inp)
        return kind, bytes(out.bytes[:size])

    def read(self, key):
        kind, raw = self.read_raw(key)
        return decode(kind, raw)

    def write(self, key, value):
        size, kind = self.info(key)
        raw = encode(kind, value, size)
        if len(raw) != size:
            raise SMCError("%s takes %d bytes, not %d" % (key, size, len(raw)))
        inp = KeyData()
        inp.key = fourcc(key)
        inp.info.size = size
        inp.data8 = CMD_WRITE
        for i, b in enumerate(raw):
            inp.bytes[i] = b
        self._call(inp)

    def key_count(self):
        return int(self.read("#KEY") or 0)

    def key_at(self, i):
        inp = KeyData()
        inp.data8 = CMD_KEY_AT
        inp.data32 = i
        return unfourcc(self._call(inp).key)
