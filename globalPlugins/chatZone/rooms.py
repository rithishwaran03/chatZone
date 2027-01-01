# -*- coding: UTF-8 -*-
"""The public lists of listening rooms and of audio chat rooms without a password.

Each room is one retained record on the relay servers. The relay forgets records after about 12 hours,
so the host's computer announces its rooms again every hour while NVDA is running.
"""
import hashlib
import json
import os
import re
import threading
import time

import wx
from logHandler import log

from . import transport

TOPIC = "mcfi" + hashlib.sha256(b"chatZone listen rooms v1").hexdigest()[:28]
TOPICS = {"listen": TOPIC, "audio": "mcfi" + hashlib.sha256(b"chatZone audio rooms v1").hexdigest()[:28]}
EVERY = 3600
KEEP = 12 * 3600
SECRET_RE = re.compile(r"^[0-9a-f]{32}$")
_timer = [None]
_sent = {}      # secret -> time of the last announcement


def mine(ctrl):
	"""Rooms created on this computer: secret -> {n, h, k, del}."""
	return ctrl.engine.d.setdefault("my_listen_rooms", {})


def _publish(record, kind):
	topic = TOPICS[kind] + "/" + hashlib.sha256(record["id"].encode("ascii")).hexdigest()[:16]
	transport._default_hub.publish(topic, transport._wrap(json.dumps(record)), 1, True)


def announce(ctrl, secret, done=None):
	"""Publishes one of our rooms (or its deletion). done(error or None) runs on the main thread."""
	room = mine(ctrl).get(secret)
	if not room:
		return
	record = {"id": secret, "n": room["n"], "h": room["h"], "del": bool(room.get("del")), "t": int(time.time())}

	def work():
		try:
			_publish(record, room.get("k", "listen"))
			error = None
		except Exception as e:
			log.debugWarning("chatZone: room not announced", exc_info=True)
			error = str(e)
		wx.CallAfter(finished, error)

	def finished(error):
		if not error:
			_sent[secret] = time.time()
			# The deletion has reached the server, so nothing more needs to be kept.
			if record["del"] and mine(ctrl).pop(secret, None) is not None:
				ctrl.engine.touch()
		if done:
			done(error)

	threading.Thread(target=work, daemon=True).start()


def create(ctrl, name, done, kind="listen"):
	secret = os.urandom(16).hex()
	mine(ctrl)[secret] = {"n": name, "h": ctrl.engine.me, "k": kind}
	ctrl.engine.touch()
	announce(ctrl, secret, done)
	return secret


def delete(ctrl, secret, done=None):
	room = mine(ctrl).get(secret)
	if room:
		room["del"] = True
		ctrl.engine.touch()
		_sent.pop(secret, None)
		announce(ctrl, secret, done)


def read(events, now):
	"""[(name, host, secret)] from the relay's records, newest room first."""
	found = {}
	for ev in events:
		try:
			r = json.loads(ev.get("message", ""))
			secret, made = str(r["id"]), int(r["t"])
			if not SECRET_RE.match(secret) or made < found.get(secret, (0,))[0]:
				continue
			found[secret] = (made, bool(r.get("del")), str(r["n"])[:60].replace('"', "'"), str(r["h"])[:24])
		except (ValueError, KeyError, TypeError, AttributeError):
			continue
	live = sorted(((v, k) for k, v in found.items() if not v[1] and now - v[0] < KEEP), reverse=True)
	return [(v[2], v[3], k) for v, k in live]


def load(done, kind="listen"):
	"""done(rooms, error) runs on the main thread."""
	def work():
		try:
			found, error = read(transport.poll(TOPICS[kind]), time.time()), None
		except Exception as e:
			found, error = [], str(e)
		wx.CallAfter(done, found, error)

	threading.Thread(target=work, daemon=True).start()


def _tick():
	try:
		from . import ui as chatui
		ctrl = chatui.controller()
		if ctrl.engine.me and transport._default_hub.connected_clients():
			for secret, room in list(mine(ctrl).items()):
				if room.get("h") == ctrl.engine.me and time.time() - _sent.get(secret, 0) >= EVERY:
					announce(ctrl, secret)
	except Exception:
		log.debugWarning("chatZone: rooms", exc_info=True)
	if _timer[0] is not None:
		_timer[0] = wx.CallLater(60000, _tick)


def start():
	_timer[0] = wx.CallLater(15000, _tick)


def stop():
	timer, _timer[0] = _timer[0], None
	if timer:
		timer.Stop()
