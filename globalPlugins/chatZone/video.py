# -*- coding: UTF-8 -*-
"""Webcam pictures for video calls, using the camera support built into Windows (avicap32). No extra libraries."""
import ctypes
import struct
from ctypes import wintypes

WM_CAP = 0x0400
SET_CALLBACK_FRAME, CONNECT, DISCONNECT = WM_CAP + 5, WM_CAP + 10, WM_CAP + 11
GET_FORMAT, GRAB = WM_CAP + 44, WM_CAP + 61
WIDTH = 240       # pictures are made about this wide, so they travel quickly


class VIDEOHDR(ctypes.Structure):
	_fields_ = [("lpData", ctypes.c_void_p), ("dwBufferLength", wintypes.DWORD), ("dwBytesUsed", wintypes.DWORD),
		("dwTimeCaptured", wintypes.DWORD), ("dwUser", ctypes.c_size_t), ("dwFlags", wintypes.DWORD),
		("dwReserved", ctypes.c_size_t * 4)]


class Camera(object):
	"""Use from the main thread only. Raises RuntimeError when there is no usable camera."""

	def __init__(self, parent_handle):
		self.hwnd = None
		self.raw = None
		cap = ctypes.WinDLL("avicap32")
		user = self.user = ctypes.WinDLL("user32")
		cap.capCreateCaptureWindowW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_int, ctypes.c_int,
			ctypes.c_int, ctypes.c_int, wintypes.HWND, ctypes.c_int]
		cap.capCreateCaptureWindowW.restype = wintypes.HWND
		user.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_void_p]
		user.SendMessageW.restype = ctypes.c_ssize_t
		user.DestroyWindow.argtypes = [wintypes.HWND]
		self.hwnd = cap.capCreateCaptureWindowW("chatZone camera", 0x40000000, 0, 0, 1, 1, parent_handle, 0)
		if not self.hwnd or not user.SendMessageW(self.hwnd, CONNECT, 0, None):
			self.close()
			raise RuntimeError("No camera was found, or another program is using it.")
		proc = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, ctypes.POINTER(VIDEOHDR))
		self.callback = proc(self._frame)
		user.SendMessageW(self.hwnd, SET_CALLBACK_FRAME, 0, ctypes.cast(self.callback, ctypes.c_void_p))
		size = user.SendMessageW(self.hwnd, GET_FORMAT, 0, None)
		if size < 40:
			self.close()
			raise RuntimeError("The camera did not tell its picture format.")
		buf = ctypes.create_string_buffer(size)
		user.SendMessageW(self.hwnd, GET_FORMAT, size, ctypes.cast(buf, ctypes.c_void_p))
		_size, self.width, self.height, _planes, self.bits, self.compression = struct.unpack_from("<IiiHHI", buf.raw)

	def _frame(self, hwnd, header):
		h = header.contents
		self.raw = ctypes.string_at(h.lpData, h.dwBytesUsed or h.dwBufferLength)
		return 1

	def grab(self):
		"""The newest picture as the camera gives it, or None."""
		self.raw = None
		if self.hwnd:
			self.user.SendMessageW(self.hwnd, GRAB, 0, None)
		return self.raw

	def close(self):
		hwnd, self.hwnd = self.hwnd, None
		if hwnd:
			self.user.SendMessageW(hwnd, SET_CALLBACK_FRAME, 0, None)
			self.user.SendMessageW(hwnd, DISCONNECT, 0, None)
			self.user.DestroyWindow(hwnd)


def _clip(v):
	return 0 if v < 0 else 255 if v > 255 else v


def to_rgb(raw, width, height, bits, compression):
	"""Returns ("jpeg", data) or (("rgb"), w, h, data), made smaller. Raises ValueError for an unknown format."""
	code = struct.pack("<I", compression)
	if code in (b"MJPG", b"mjpg"):
		return ("jpeg", raw)
	h = abs(height)
	step = max(1, -(-width // WIDTH))
	w2, h2 = width // step, h // step
	out = bytearray(w2 * h2 * 3)
	rgb = compression == 0 and bits in (24, 32)
	if not rgb and code not in (b"YUY2", b"YUYV", b"UYVY", b"I420", b"IYUV", b"YV12", b"NV12"):
		raise ValueError("unknown camera format %r, %d bits" % (code, bits))
	need = ((width * bits // 8 + 3) & ~3) * h if rgb else width * h * (2 if code in (b"YUY2", b"YUYV", b"UYVY") else 3 / 2)
	if len(raw) < need:
		raise ValueError("incomplete camera picture")
	o = 0
	for row in range(h2):
		y = row * step
		if rgb:
			n = bits // 8
			stride = (width * n + 3) & ~3
			start = ((h - 1 - y) if height > 0 else y) * stride
			line = raw[start:start + width * n]
			end = o + w2 * 3
			for channel in range(3):
				out[o + channel:end:3] = line[2 - channel::n * step][:w2]
			o = end
			continue
		for col in range(w2):
			x = col * step
			if code in (b"YUY2", b"YUYV", b"UYVY"):
				pair = y * width * 2 + (x & ~1) * 2
				first = 1 if code == b"UYVY" else 0
				lum = raw[y * width * 2 + x * 2 + first]
				u, v = raw[pair + 1 - first], raw[pair + 3 - first]
			else:
				lum = raw[y * width + x]
				if code == b"NV12":
					i = width * h + (y // 2) * width + (x & ~1)
					u, v = raw[i], raw[i + 1]
				else:
					i = width * h + (y // 2) * (width // 2) + x // 2
					u, v = raw[i], raw[i + width * h // 4]
					if code == b"YV12":
						u, v = v, u
			c, d, e = 298 * (lum - 16) + 128, u - 128, v - 128
			out[o] = _clip((c + 409 * e) >> 8)
			out[o + 1] = _clip((c - 100 * d - 208 * e) >> 8)
			out[o + 2] = _clip((c + 516 * d) >> 8)
			o += 3
	return ("rgb", w2, h2, bytes(out))
