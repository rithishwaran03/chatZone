# -*- coding: UTF-8 -*-
"""Live voice calls inside chatZone.

Sound goes from the microphone, is made smaller (G.711 mu-law, 8 kHz), encrypted with a key only the
people invited to the call have, and passed through the built-in relay servers to the others' speakers.
"""
import array
import ctypes
import hashlib
import os
import struct
import threading
import time
import uuid
from ctypes import wintypes

from . import crypto, mqtt, winaudio
from .transport import SERVERS, PREFIX

RATE = 8000
CHUNK_MS = 160
AUDIO, HELLO, BYE, VIDEO, TEXT, NOTE = 0, 1, 2, 3, 4, 5
END = 6   # this room was deleted: everyone leaves
HEAD = struct.Struct("!8sBI")   # sender, kind, number
GONE_AFTER = 15
QUIET = 400                     # softer than this is silence and is not sent
MAX_PEOPLE = 8
ROOMS = PREFIX + "mcvroomlist"


def _encode_one(sample):
	sign = 0x80 if sample < 0 else 0
	sample = min(abs(sample), 32635) + 0x84
	exp = sample.bit_length() - 8
	return ~(sign | (exp << 4) | ((sample >> (exp + 3)) & 0x0F)) & 0xFF


def _decode_one(byte):
	byte = ~byte & 0xFF
	value = ((((byte & 0x0F) << 3) + 0x84) << ((byte >> 4) & 7)) - 0x84
	return -value if byte & 0x80 else value


_enc = []
_dec = [_decode_one(b) for b in range(256)]


def encode(pcm):
	if not _enc:
		_enc.extend(_encode_one(n - 65536 if n > 32767 else n) for n in range(65536))
	return bytes(map(_enc.__getitem__, array.array("H", pcm)))


def decode(data):
	return array.array("h", map(_dec.__getitem__, data)).tobytes()


class Speaker(object):
	"""Plays 16 bit mono sound as it arrives (Windows waveOut). One for each person, so Windows mixes them."""

	def __init__(self, rate=RATE):
		w = self.w = ctypes.WinDLL("winmm")
		hw, header = ctypes.c_void_p, ctypes.POINTER(winaudio.WAVEHDR)
		w.waveOutOpen.argtypes = [ctypes.POINTER(hw), wintypes.UINT, ctypes.POINTER(winaudio.WAVEFORMATEX),
			ctypes.c_size_t, ctypes.c_size_t, wintypes.DWORD]
		for name in ("waveOutPrepareHeader", "waveOutUnprepareHeader", "waveOutWrite"):
			getattr(w, name).argtypes = [hw, header, wintypes.UINT]
		for name in ("waveOutReset", "waveOutClose"):
			getattr(w, name).argtypes = [hw]
		fmt = winaudio.WAVEFORMATEX(1, 1, rate, rate * 2, 2, 16, 0)
		self.handle = hw()
		if w.waveOutOpen(ctypes.byref(self.handle), winaudio.WAVE_MAPPER, ctypes.byref(fmt), 0, 0, 0):
			raise RuntimeError("The speaker could not be opened.")
		self.queue = []
		self.size = ctypes.sizeof(winaudio.WAVEHDR)

	def _free(self, everything=False):
		while self.queue and (everything or self.queue[0][1].dwFlags & winaudio.WHDR_DONE):
			_buf, hdr = self.queue.pop(0)
			self.w.waveOutUnprepareHeader(self.handle, ctypes.byref(hdr), self.size)

	def play(self, pcm):
		self._free()
		# If more than about a second is waiting, the network was slow: skip to stay live.
		if len(self.queue) > 1000 // CHUNK_MS:
			self.w.waveOutReset(self.handle)
			self._free(True)
		buf = ctypes.create_string_buffer(pcm, len(pcm))
		hdr = winaudio.WAVEHDR()
		hdr.lpData = ctypes.addressof(buf)
		hdr.dwBufferLength = len(pcm)
		self.queue.append((buf, hdr))
		self.w.waveOutPrepareHeader(self.handle, ctypes.byref(hdr), self.size)
		self.w.waveOutWrite(self.handle, ctypes.byref(hdr), self.size)

	def close(self):
		self.w.waveOutReset(self.handle)
		self._free(True)
		self.w.waveOutClose(self.handle)


class Call(object):
	"""One voice call. notify(event, name) reports "joined", "left" and "error"."""

	def __init__(self, secret, name, notify, echo=False, on_video=None, max_people=MAX_PEOPLE):
		self.max_people = max_people
		self.recorder = None
		self.advert = None   # an open room announces itself here
		self.name, self.notify = name, notify
		self.on_video = on_video
		# A test call plays our own voice after it has been through the server.
		self.echo, self.echo_speaker = echo, None
		self.sent = self.returned = self.number_heard = 0
		self.key = hashlib.sha512(b"chatZone call key|" + secret.encode("ascii")).digest()
		self.topic = PREFIX + "mcv" + hashlib.sha256(b"chatZone call topic|" + secret.encode("ascii")).hexdigest()[:30]
		self.me = os.urandom(8)
		self.number = 0
		self.muted = False
		self.deaf = False
		self.ended = False
		self.people = {}      # sender -> {name, seen, number, speaker}
		self.lock = threading.RLock()
		self.done = threading.Event()
		self.clients = []
		self.mic = None
		self.tail = 0

	def start(self):
		"""Raises RuntimeError when the microphone cannot be used."""
		self.mic = winaudio.Microphone(self._heard, rate=RATE, chunk_ms=CHUNK_MS)
		self.mic.start()
		for host, port, tls in SERVERS:
			c = mqtt.Client(host, port, tls, "fmv" + uuid.uuid4().hex[:12], self._packet, clean=True, keepalive=30)
			c.set_topics([self.topic])
			c.start()
			self.clients.append(c)
		threading.Thread(target=self._hello, daemon=True).start()

	def _send(self, kind, payload=b""):
		with self.lock:
			self.number += 1
			data = crypto.seal(self.key, HEAD.pack(self.me, kind, self.number) + payload)
		# Everyone listens on every server, so one copy on the first working server is enough.
		for c in self.clients:
			if c.connected:
				try:
					c.publish(self.topic, data, qos=0)
					return
				except mqtt.MqttError:
					continue

	def end_room(self):
		for i in range(3):
			self._send(END)

	def send_video(self, jpeg):
		if self.people and not self.done.is_set() and len(jpeg) <= 60000:
			self._send(VIDEO, jpeg)

	def send_text(self, text, kind=TEXT):
		self._send(kind, text[:2000].encode("utf-8"))

	def _record(self, source, pcm):
		r = self.recorder
		if r:
			r.add(source, pcm)

	def _heard(self, pcm):
		if self.muted or self.done.is_set() or not (self.people or self.echo):
			return
		samples = array.array("h", pcm)
		if samples and max(max(samples), -min(samples)) >= QUIET:
			self.tail = 4   # keep sending briefly, so word endings are not cut off
		elif self.tail:
			self.tail -= 1
		else:
			return
		self._record(self.me, pcm)
		self.sent += 1
		self._send(AUDIO, encode(pcm))

	def _hello(self):
		while not self.done.is_set():
			self._send(HELLO, self.name.encode("utf-8")[:80])
			if self.advert:
				for c in self.clients:
					if c.connected:
						try:
							c.publish(ROOMS, self.advert(len(self.people) + 1), qos=0)
							break
						except mqtt.MqttError:
							continue
			now = time.time()
			with self.lock:
				gone = [k for k, p in self.people.items() if now - p["seen"] > GONE_AFTER]
			for k in gone:
				self._remove(k)
			self.done.wait(3 if any(c.connected for c in self.clients) else 0.5)

	def _packet(self, topic, data, retain):
		if retain or self.done.is_set():
			return
		try:
			plain = crypto.open_sealed(self.key, data)
			sender, kind, number = HEAD.unpack_from(plain)
		except (ValueError, struct.error):
			return
		payload = plain[HEAD.size:]
		if sender == self.me:
			if self.echo and kind == AUDIO:
				self._echo(number, payload)
			return
		if kind == BYE:
			return self._remove(sender)
		if kind == END:
			p = self.people.get(sender)
			if p and not self.ended:
				self.ended = True
				self.notify("ended", p["name"])
			return
		joined = None
		with self.lock:
			if self.done.is_set():
				return
			p = self.people.get(sender)
			if p is None:
				if kind != HELLO or len(self.people) >= self.max_people:
					return
				p = self.people[sender] = {"name": payload.decode("utf-8", "replace"), "number": 0, "speaker": None}
				joined = p["name"]
			if kind == VIDEO:
				# Pictures are counted apart, so a late picture never makes the sound be dropped.
				if number > p.get("vnumber", 0):
					p["vnumber"], p["seen"] = number, time.time()
					if self.on_video:
						self.on_video(p["name"], payload)
				return
			if kind in (TEXT, NOTE):
				if number > p.get("tnumber", 0):
					p["tnumber"], p["seen"] = number, time.time()
					self.notify("text" if kind == TEXT else "note", (p["name"], payload.decode("utf-8", "replace")))
				return
			if number <= p["number"]:
				return
			p["number"], p["seen"] = number, time.time()
			if kind == AUDIO and not self.deaf:
				try:
					if p["speaker"] is None:
						p["speaker"] = Speaker()
					pcm = decode(payload)
					p["speaker"].play(pcm)
					self._record(sender, pcm)
				except Exception as e:
					self.notify("error", str(e))
		if joined is not None:
			self._send(HELLO, self.name.encode("utf-8")[:80])
			self.notify("joined", joined)

	def _echo(self, number, payload):
		with self.lock:
			if self.done.is_set() or number <= self.number_heard:
				return
			self.number_heard = number
			self.returned += 1
			try:
				if self.echo_speaker is None:
					self.echo_speaker = Speaker()
				self.echo_speaker.play(decode(payload))
			except Exception as e:
				self.notify("error", str(e))

	def connected(self):
		return any(c.connected for c in self.clients)

	def _remove(self, sender):
		with self.lock:
			p = self.people.pop(sender, None)
			if p and p["speaker"]:
				p["speaker"].close()
		if p:
			self.notify("left", p["name"])

	def names(self):
		with self.lock:
			return [p["name"] for p in self.people.values()]

	def stop(self):
		if self.done.is_set():
			return
		try:
			self._send(BYE)
		finally:
			self.done.set()
			if self.mic:
				self.mic.stop()
			for c in self.clients:
				c.stop()
			with self.lock:
				for p in self.people.values():
					if p["speaker"]:
						p["speaker"].close()
				self.people.clear()
				if self.echo_speaker:
					self.echo_speaker.close()
