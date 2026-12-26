"""PC 에서 나는 소리(상대 목소리)를 그대로 받는다 — 윈도우 WASAPI 루프백을 ctypes 로 직접 부른다(추가 설치 없음).

마이크가 아니라 「지금 쓰는 스피커 · 이어폰으로 나가는 소리」를 받으므로 이어폰을 껴도 된다.
16kHz · 한 채널 · float32 로 받아 on_audio(배열) 로 넘긴다. 아무 소리도 안 날 때는 윈도우가 조각을 주지 않으므로 그만큼 조용한 소리로 채운다.
"""
import ctypes
import threading
import time
from ctypes import POINTER, byref, c_longlong, c_uint32, c_uint64, c_void_p, wintypes

import numpy as np

RATE = 16000
HRESULT = ctypes.c_long
ole32 = ctypes.OleDLL("ole32")
ole32.CoTaskMemFree.argtypes = [c_void_p]
ole32.CoTaskMemFree.restype = None


class GUID(ctypes.Structure):
    _fields_ = [("a", wintypes.DWORD), ("b", wintypes.WORD), ("c", wintypes.WORD), ("d", ctypes.c_ubyte * 8)]

    def __init__(self, s):
        super().__init__()
        ole32.CLSIDFromString(ctypes.c_wchar_p(s), byref(self))


class WAVEFORMATEX(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("tag", wintypes.WORD), ("ch", wintypes.WORD), ("rate", wintypes.DWORD), ("bps", wintypes.DWORD),
                ("align", wintypes.WORD), ("bits", wintypes.WORD), ("extra", wintypes.WORD)]


CLSID_ENUM = GUID("{BCDE0395-E52F-467C-8E3D-C4579291692E}")
IID_ENUM = GUID("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
IID_CLIENT = GUID("{1CB9AD4C-DBFA-4C32-B178-C2F568A703B2}")
IID_CAPTURE = GUID("{C8ADBD64-E71E-48A0-A4DE-185C395CD317}")
LOOPBACK, AUTOCONVERT, SRC_QUALITY = 0x00020000, 0x80000000, 0x08000000
SILENT = 0x2


def _call(obj, index, *args, types=()):
    """COM 객체의 index 번째 함수를 부른다. 실패하면 OSError."""
    table = ctypes.cast(obj, POINTER(POINTER(c_void_p))).contents
    fn = ctypes.WINFUNCTYPE(HRESULT, c_void_p, *types)(table[index])
    hr = fn(obj, *args)
    if hr < 0:
        raise OSError("WASAPI 0x%08X (함수 %d)" % (hr & 0xFFFFFFFF, index))
    return hr


def _release(obj):
    if obj:
        table = ctypes.cast(obj, POINTER(POINTER(c_void_p))).contents
        ctypes.WINFUNCTYPE(ctypes.c_ulong, c_void_p)(table[2])(obj)


class Loopback(threading.Thread):
    def __init__(self, on_audio, on_state=None):
        super().__init__(daemon=True, name="loopback")
        self.on_audio, self.on_state = on_audio, on_state or (lambda s: None)
        self.stop_flag = threading.Event()

    def stop(self):
        self.stop_flag.set()

    def _default(self, enum):
        dev = c_void_p()
        _call(enum, 4, 0, 0, byref(dev), types=(ctypes.c_int, ctypes.c_int, POINTER(c_void_p)))   # 재생 장치 · 기본
        pid = c_void_p()
        _call(dev, 5, byref(pid), types=(POINTER(c_void_p),))
        name = ctypes.wstring_at(pid.value)
        ole32.CoTaskMemFree(pid)
        return dev, name

    def run(self):
        ole32.CoInitializeEx(None, 0)
        while not self.stop_flag.is_set():
            try:
                self._session()
            except OSError as e:                    # 이어폰을 꽂거나 빼면 장치가 사라진다 — 다시 붙는다
                self.on_state("소리 장치를 다시 찾는 중 (%s)" % e)
                time.sleep(1)

    def _session(self):
        enum, dev, client, cap = c_void_p(), c_void_p(), c_void_p(), c_void_p()
        try:
            ole32.CoCreateInstance(byref(CLSID_ENUM), None, 23, byref(IID_ENUM), byref(enum))
            dev, name = self._default(enum)
            _call(dev, 3, byref(IID_CLIENT), 23, None, byref(client),
                  types=(POINTER(GUID), wintypes.DWORD, c_void_p, POINTER(c_void_p)))
            fmt = WAVEFORMATEX(3, 1, RATE, RATE * 4, 4, 32, 0)
            _call(client, 3, 0, LOOPBACK | AUTOCONVERT | SRC_QUALITY, 20_000_000, 0, byref(fmt), None,
                  types=(ctypes.c_int, wintypes.DWORD, c_longlong, c_longlong, POINTER(WAVEFORMATEX), c_void_p))
            _call(client, 14, byref(IID_CAPTURE), byref(cap), types=(POINTER(GUID), POINTER(c_void_p)))
            _call(client, 10)
            self.on_state("")
            self._pump(enum, name, cap)
            _call(client, 11)
        finally:
            for o in (cap, client, dev, enum):
                _release(o)

    def _pump(self, enum, name, cap):
        data, frames, flags = c_void_p(), c_uint32(), wintypes.DWORD()
        fed, t0, check = 0, time.perf_counter(), time.perf_counter()
        while not self.stop_flag.is_set():
            got = []
            while True:
                n = c_uint32()
                _call(cap, 5, byref(n), types=(POINTER(c_uint32),))
                if not n.value:
                    break
                _call(cap, 3, byref(data), byref(frames), byref(flags), None, None,
                      types=(POINTER(c_void_p), POINTER(c_uint32), POINTER(wintypes.DWORD), POINTER(c_uint64), POINTER(c_uint64)))
                k = frames.value
                if flags.value & SILENT or not data.value:
                    got.append(np.zeros(k, np.float32))
                else:
                    got.append(np.frombuffer(ctypes.string_at(data.value, k * 4), np.float32).copy())
                _call(cap, 4, k, types=(c_uint32,))
            fed += sum(len(g) for g in got)
            lack = int((time.perf_counter() - t0) * RATE) - fed
            if lack > RATE // 4:                    # 0.25초 넘게 아무것도 안 왔다 = 조용하다
                got.append(np.zeros(lack, np.float32))
                fed += lack
            elif lack < -RATE:                      # 시계보다 소리가 앞서면(장치 시계 차이) 기준을 다시 잡는다
                t0, fed = time.perf_counter(), 0
            if got:
                self.on_audio(np.concatenate(got))
            if time.perf_counter() - check > 2:     # 기본 장치가 바뀌었으면(이어폰 연결 등) 그쪽으로 옮긴다
                check = time.perf_counter()
                d, now = self._default(enum)
                _release(d)
                if now != name:
                    return
            time.sleep(0.03)


if __name__ == "__main__":
    level = []
    lb = Loopback(lambda a: level.append((len(a), float(np.abs(a).max() if len(a) else 0))), print)
    lb.start()
    time.sleep(3)
    lb.stop()
    print("받은 길이 %.2f초 · 가장 큰 소리 %.4f" % (sum(n for n, _ in level) / RATE, max(m for _, m in level)))
