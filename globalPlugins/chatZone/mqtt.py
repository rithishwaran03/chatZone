# -*- coding: UTF-8 -*-
"""A small MQTT 3.1.1 client that uses only the Python standard library (NVDA cannot install extra packages).

One Client keeps one connection to one broker alive, reconnects by itself, subscribes to a set of topics,
and publishes with QoS 0 or QoS 1 (waits for the broker's PUBACK).
"""
import itertools
import socket
import ssl
import struct
import threading
import time


class MqttError(Exception):
	pass


def _remaining(n):
	out = bytearray()
	while True:
		b = n % 128
		n //= 128
		if n:
			b |= 0x80
		out.append(b)
		if not n:
			return bytes(out)


def _s(text):
	b = text.encode("utf-8")
	return struct.pack("!H", len(b)) + b


def _packet(first, body=b""):
	return bytes([first]) + _remaining(len(body)) + body


class Client(object):
	def __init__(self, host, port, tls, client_id, on_message, on_state=None, clean=False, keepalive=40):
		self.host, self.port, self.tls = host, port, tls
		self.client_id = client_id
		self.on_message = on_message
		self.on_state = on_state or (lambda ok: None)
		self.clean = clean
		self.keepalive = keepalive
		self.name = "%s:%d" % (host, port)
		self.sock = None
		self.connected = False
		self.subscribed = threading.Event()
		self._want = []                 # topics we want (kept in order)
		self._have = set()              # topics subscribed on the current connection
		self._lock = threading.RLock()  # state
		self._wlock = threading.Lock()  # socket writes
		self._ids = itertools.cycle(range(1, 65536))
		self._acks = {}
		self._stop = threading.Event()
		self._thread = None
		self.last_error = ""

	# ------------------------------------------------------------ control
	def start(self):
		if self._thread is None:
			self._thread = threading.Thread(target=self._run, daemon=True, name="mqtt-" + self.name)
			self._thread.start()

	def stop(self):
		self._stop.set()
		self._close()
		self._set_connected(False)

	def set_topics(self, topics):
		with self._lock:
			new = list(dict.fromkeys(topics))
			old = self._want
			self._want = new
			if not self.connected:
				return
			add = [t for t in new if t not in self._have]
			drop = [t for t in old if t not in new and t in self._have]
		try:
			if drop:
				self._unsubscribe(drop)
			if add:
				self._subscribe(add)
		except Exception:
			self._close()

	def _set_connected(self, ok):
		with self._lock:
			if self.connected == ok:
				return
			self.connected = ok
		try:
			self.on_state(ok)
		except Exception:
			pass

	# ------------------------------------------------------------ sending
	def _send(self, data):
		s = self.sock
		if s is None:
			raise MqttError("not connected")
		with self._wlock:
			try:
				s.sendall(data)
			except Exception as e:
				raise MqttError(str(e) or e.__class__.__name__)

	def publish(self, topic, payload, qos=1, retain=False, timeout=12):
		"""Publish. With qos=1 this waits for the broker to confirm and raises MqttError if it does not."""
		if not self.connected:
			raise MqttError("not connected")
		first = 0x30 | (qos << 1) | (1 if retain else 0)
		body = _s(topic)
		ev = None
		pid = 0
		if qos:
			pid = next(self._ids)
			ev = threading.Event()
			self._acks[pid] = ev
			body += struct.pack("!H", pid)
		body += payload
		try:
			self._send(_packet(first, body))
			if ev is not None and not ev.wait(timeout):
				raise MqttError("no confirmation from %s" % self.name)
		finally:
			if pid:
				self._acks.pop(pid, None)

	def _subscribe(self, topics):
		for i in range(0, len(topics), 20):
			chunk = topics[i:i + 20]
			pid = next(self._ids)
			body = struct.pack("!H", pid) + b"".join(_s(t) + b"\x01" for t in chunk)
			self._send(_packet(0x82, body))
			with self._lock:
				self._have.update(chunk)

	def _unsubscribe(self, topics):
		for i in range(0, len(topics), 20):
			chunk = topics[i:i + 20]
			pid = next(self._ids)
			self._send(_packet(0xA2, struct.pack("!H", pid) + b"".join(_s(t) for t in chunk)))
			with self._lock:
				self._have.difference_update(chunk)

	# ------------------------------------------------------------ connection loop
	def _close(self):
		s, self.sock = self.sock, None
		if s is not None:
			try:
				s.close()
			except Exception:
				pass

	def _recv(self, n, timeout):
		s = self.sock
		buf = b""
		end = time.time() + timeout
		while len(buf) < n:
			left = end - time.time()
			if left <= 0:
				raise socket.timeout()
			s.settimeout(left)
			chunk = s.recv(n - len(buf))
			if not chunk:
				raise MqttError("connection closed")
			buf += chunk
		return buf

	def _read_packet(self, wait):
		"""Returns (type, flags, body) or None when nothing arrived within `wait` seconds."""
		try:
			h = self._recv(1, wait)
		except socket.timeout:
			return None
		n, mult = 0, 1
		while True:
			b = self._recv(1, 20)[0]
			n += (b & 0x7F) * mult
			if not b & 0x80:
				break
			mult *= 128
			if mult > 128 ** 3:
				raise MqttError("bad packet")
		body = self._recv(n, 30) if n else b""
		return h[0] >> 4, h[0] & 0x0F, body

	def _connect_once(self):
		raw = socket.create_connection((self.host, self.port), timeout=10)
		try:
			raw.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
		except Exception:
			pass
		if self.tls:
			ctx = ssl.create_default_context()
			self.sock = ctx.wrap_socket(raw, server_hostname=self.host)
		else:
			self.sock = raw
		flags = 0x02 if self.clean else 0x00
		body = _s("MQTT") + bytes([4, flags]) + struct.pack("!H", self.keepalive) + _s(self.client_id)
		self._send(_packet(0x10, body))
		pkt = self._read_packet(10)
		if not pkt or pkt[0] != 2 or len(pkt[2]) < 2:
			raise MqttError("no CONNACK")
		if pkt[2][1] != 0:
			raise MqttError("broker refused the connection (code %d)" % pkt[2][1])
		with self._lock:
			self._have = set()
			want = list(self._want)
		self._set_connected(True)
		if want:
			self._subscribe(want)

	def _run(self):
		delay = 2
		while not self._stop.is_set():
			try:
				self._connect_once()
				delay = 2
				last_rx = time.time()
				last_ping = time.time()
				while not self._stop.is_set():
					pkt = self._read_packet(1.0)
					now = time.time()
					if pkt is None:
						if now - last_rx > self.keepalive * 1.6:
							raise MqttError("connection lost")
						if now - last_ping >= self.keepalive / 2.0:
							self._send(b"\xC0\x00")
							last_ping = now
						continue
					last_rx = now
					self._handle(*pkt)
			except Exception as e:
				self.last_error = str(e) or e.__class__.__name__
			finally:
				self._close()
				self._set_connected(False)
			if self._stop.wait(delay):
				break
			delay = min(delay * 2, 60)

	def _handle(self, ptype, flags, body):
		if ptype == 3:  # PUBLISH
			qos = (flags >> 1) & 3
			retain = bool(flags & 1)
			tl = struct.unpack("!H", body[:2])[0]
			topic = body[2:2 + tl].decode("utf-8", "replace")
			pos = 2 + tl
			pid = 0
			if qos:
				pid = struct.unpack("!H", body[pos:pos + 2])[0]
				pos += 2
			payload = body[pos:]
			if qos == 1:
				self._send(_packet(0x40, struct.pack("!H", pid)))
			try:
				self.on_message(topic, payload, retain)
			except Exception:
				pass
		elif ptype == 4:  # PUBACK
			pid = struct.unpack("!H", body[:2])[0]
			ev = self._acks.get(pid)
			if ev:
				ev.set()
		elif ptype == 9:  # SUBACK
			self.subscribed.set()
