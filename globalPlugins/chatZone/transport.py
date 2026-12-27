# -*- coding: UTF-8 -*-
"""Message transport of chatZone: built-in relay servers, with automatic failover. The server addresses are kept hidden and are not user settings.

Everything that passes through a broker is already encrypted by the engine (see crypto.py); a broker only
moves random-looking bytes between hashed topic names.

* The add-on is connected to ALL servers in SERVERS at the same time. Every message is published to every
  connected server and every server is listened to. The same message arriving twice is dropped (its id is a
  hash of the bytes), so if one server is down the other one simply carries on, and when it comes back nothing
  needs to be switched.
* Messages use QoS 1 and a persistent session, so a broker that supports it keeps them for a while for a
  user who is offline. The engine also re-sends messages that were never confirmed as delivered.
* The public directory and user list are one retained record per user (topic ".../<hash>").
* Files are too big for MQTT. They are still encrypted and are stored on a built-in file server (FILE_SERVER).
"""
import hashlib
import json
import os
import queue
import threading
import time
import urllib.error
import urllib.request
import uuid

from . import mqtt
from .sec import reveal

SERVERS = [tuple(x) for x in json.loads(reveal("HhxPKAQ9Ljg6BFtcVEcleWpp6+XL/Mzj7/u+2sXK+pGtzaW93DgFaB85MigxP0ZZThVgZn5lF+nP+Mji4+eypsHO/uQ="))]
PREFIX = "friendsmirror/v1/"
RETAINED = ("mcd", "mcfi")   # directory and finder index: one retained record per user
MAX_BODY = 3900
FILE_SERVER = reveal("LTMZOgVoanImXlhIC0xj")
UA = {"User-Agent": "FriendsMirror/1.1"}
MAX_FILE = 14 * 1024 * 1024
POLL_WAIT = 2.0


class NetError(Exception):
	def __init__(self, message, code=0, retry_after=0):
		super().__init__(message)
		self.code = code
		self.retry_after = retry_after


def _client_id():
	"""One stable id per computer, so the broker can keep queued messages for this device."""
	env = os.environ.get("FRIENDSMIRROR_CLIENT_ID")
	if env:
		return env
	try:
		import globalVars
		folder = os.path.join(globalVars.appArgs.configPath, "myChat")
	except Exception:
		folder = os.path.join(os.path.expanduser("~"), ".friendsmirror")
	path = os.path.join(folder, "mqtt_client_id.txt")
	try:
		with open(path, "r", encoding="ascii") as f:
			v = f.read().strip()
		if v:
			return v
	except Exception:
		pass
	v = "fm" + uuid.uuid4().hex[:16]
	try:
		os.makedirs(folder, exist_ok=True)
		with open(path, "w", encoding="ascii") as f:
			f.write(v)
	except Exception:
		pass
	return v


def _wrap(text, ts=None):
	return json.dumps({"ts": int(ts or time.time()), "b": text}, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _unwrap(payload, base_topic):
	try:
		obj = json.loads(payload.decode("utf-8"))
		body = obj["b"]
		ts = int(obj.get("ts") or 0)
	except Exception:
		return None
	if not isinstance(body, str):
		return None
	now = time.time()
	if ts <= 0 or ts > now + 120:
		ts = int(now)
	return {"event": "message", "id": hashlib.sha256(payload).hexdigest()[:24], "time": ts, "topic": base_topic, "message": body}


def _base(full_topic):
	if not full_topic.startswith(PREFIX):
		return None
	return full_topic[len(PREFIX):].split("/")[0]


class Hub(object):
	"""All broker connections of one signed-in account."""

	def __init__(self):
		self.lock = threading.RLock()
		self.clients = []
		self.topics = []
		self.on_event = None
		self.on_status = None
		self.up = {}
		self.running = False
		self.status = None

	def start(self, topics, on_event, on_status, client_id=None):
		with self.lock:
			self._stop_locked()
			self.on_event, self.on_status = on_event, on_status
			self.topics = list(topics)
			self.running = True
			self.up = {}
			self.status = None
			cid = client_id or _client_id()
			for host, port, tls in list(SERVERS):
				c = mqtt.Client(host, port, tls, cid, self._message, on_state=None, clean=False)
				c.on_state = (lambda ok, c=c: self._state(c, ok))
				c.set_topics([PREFIX + t for t in self.topics])
				self.clients.append(c)
			for c in self.clients:
				c.start()

	def set_topics(self, topics):
		with self.lock:
			self.topics = list(topics)
			for c in self.clients:
				c.set_topics([PREFIX + t for t in self.topics])

	def stop(self):
		with self.lock:
			self._stop_locked()

	def _stop_locked(self):
		for c in self.clients:
			try:
				c.stop()
			except Exception:
				pass
		self.clients = []
		self.running = False

	def _state(self, client, ok):
		with self.lock:
			self.up[client.name] = ok
			now_up = any(self.up.values())
			if now_up == self.status:
				return
			self.status = now_up
			cb = self.on_status
		if cb:
			try:
				cb(now_up)
			except Exception:
				pass

	def _message(self, topic, payload, retain):
		base = _base(topic)
		if base is None:
			return
		ev = _unwrap(payload, base)
		if ev and self.on_event:
			self.on_event(ev)

	def connected_clients(self):
		with self.lock:
			return [c for c in self.clients if c.connected]

	def publish(self, topic, payload, qos, retain, timeout=12):
		"""Publish to every connected server. Succeeds when at least one server confirmed."""
		cs = self.connected_clients()
		if not cs:
			raise NetError("not connected", 0)
		results = []

		def one(c):
			try:
				c.publish(PREFIX + topic, payload, qos, retain, timeout)
				results.append(None)
			except Exception as e:
				results.append(str(e) or e.__class__.__name__)
		threads = [threading.Thread(target=one, args=(c,), daemon=True) for c in cs]
		for t in threads:
			t.start()
		for t in threads:
			t.join(timeout + 3)
		if not any(r is None for r in results):
			raise NetError(next((r for r in results if r), "no server confirmed"), 0)


_default_hub = Hub()


def _publish(hub, topic, text, cache):
	data = text.encode("utf-8")
	if len(data) > MAX_BODY:
		raise NetError("message too long", 413)
	retain = topic.startswith(RETAINED)
	ts = None
	if retain:
		# a stable claim time (the account's creation time) so that republishing does not change the order of claims
		try:
			ts = int(json.loads(text).get("c") or 0) or None
		except Exception:
			ts = None
		topic = topic + "/" + hashlib.sha256(data).hexdigest()[:16]
	hub.publish(topic, _wrap(text, ts), 1 if cache else 0, retain)


def post(topic, text, cache=True, timeout=20, server=None):
	_publish(_default_hub, topic, text, cache)


def poll(topic, since="12h", timeout=20):
	"""Read the retained records of a directory or index topic from every server.

	Returns events (oldest first). Raises NetError when no server could be reached."""
	found = {}
	flock = threading.Lock()
	ok = []

	def work(host, port, tls):
		def on_msg(t, payload, retain):
			base = _base(t)
			ev = _unwrap(payload, base) if base else None
			if ev:
				with flock:
					old = found.get(t)
					if old is None or ev["time"] > old["time"]:
						found[t] = ev
		c = mqtt.Client(host, port, tls, "fmp" + uuid.uuid4().hex[:12], on_msg, clean=True, keepalive=30)
		c.start()
		try:
			end = time.time() + 8
			while not c.connected and time.time() < end:
				time.sleep(0.05)
			if not c.connected:
				return
			c.set_topics([PREFIX + topic + "/+"])
			c.subscribed.wait(5)
			time.sleep(POLL_WAIT)
			ok.append(1)
		finally:
			c.stop()

	threads = [threading.Thread(target=work, args=s, daemon=True) for s in list(SERVERS)]
	for t in threads:
		t.start()
	for t in threads:
		t.join(timeout)
	if not ok:
		raise NetError("could not reach any server", 0)
	return sorted(found.values(), key=lambda e: e["time"])


class Sender(threading.Thread):
	"""Sends queued messages one after another, with retries."""

	def __init__(self, on_connection=None, hub=None):
		super().__init__(daemon=True)
		self.q = queue.Queue()
		self.stop_flag = threading.Event()
		self.on_connection = on_connection
		self.hub = hub or _default_hub

	def put(self, topic, text, cache=True, cb=None):
		"""cb(error_or_None) is called from the sender thread."""
		self.q.put({"topic": topic, "text": text, "cache": cache, "cb": cb, "tries": 0})

	def pending(self):
		return self.q.qsize()

	def stop(self):
		self.stop_flag.set()
		self.q.put(None)

	def run(self):
		while not self.stop_flag.is_set():
			item = self.q.get()
			if item is None:
				break
			try:
				_publish(self.hub, item["topic"], item["text"], item["cache"])
			except NetError as e:
				item["tries"] += 1
				limit = 12 if item["cache"] else 2
				if item["tries"] >= limit or e.code in (400, 413):
					if item["cb"]:
						self._cb(item["cb"], str(e))
				else:
					wait = min(2 * item["tries"], 20)
					if self.stop_flag.wait(wait):
						break
					self.q.put(item)
				continue
			if item["cb"]:
				self._cb(item["cb"], None)
			if self.stop_flag.wait(0.05):
				break

	@staticmethod
	def _cb(cb, err):
		try:
			cb(err)
		except Exception:
			pass


class Stream(object):
	"""Listens to every topic of the user on every server and reports each new message."""

	def __init__(self, topics, get_since, on_event, on_state, hub=None, client_id=None):
		self.topics = list(topics)
		self.get_since = get_since
		self.on_event = on_event
		self.on_state = on_state
		self.hub = hub or _default_hub
		self.client_id = client_id

	def start(self):
		self.hub.start(self.topics, self.on_event, self.on_state, self.client_id)

	def set_topics(self, topics):
		topics = list(topics)
		if topics != self.topics:
			self.topics = topics
			self.hub.set_topics(topics)

	def stop(self):
		self.hub.stop()

	def is_alive(self):
		return self.hub.running


# ---------------------------------------------------------------- files (too big for MQTT)
def upload(topic, filename, data, timeout=180):
	"""Upload encrypted bytes to the file host. Returns the download address."""
	headers = dict(UA, **{"Filename": filename, "Content-Type": "application/octet-stream"})
	req = urllib.request.Request("%s/%s" % (FILE_SERVER, topic), data=data, headers=headers, method="PUT")
	try:
		with urllib.request.urlopen(req, timeout=timeout) as r:
			info = json.loads(r.read().decode("utf-8", "replace"))
	except urllib.error.HTTPError as e:
		raise NetError("HTTP %d" % e.code, e.code)
	except Exception as e:
		raise NetError(str(e) or e.__class__.__name__)
	url = (info.get("attachment") or {}).get("url")
	if not url:
		raise NetError("The file was not accepted")
	return url


def download(url, limit=MAX_FILE + 4096, timeout=180):
	if not url.startswith(FILE_SERVER + "/"):
		raise NetError("Unknown file address")
	try:
		with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
			data = r.read(limit + 1)
	except urllib.error.HTTPError as e:
		raise NetError("HTTP %d" % e.code, e.code)
	except Exception as e:
		raise NetError(str(e) or e.__class__.__name__)
	if len(data) > limit:
		raise NetError("The file is too large")
	return data
