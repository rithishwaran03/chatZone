# -*- coding: UTF-8 -*-
"""Calls. Voice and video calls run inside chatZone. Invitations from older versions still open in the browser.

A call invitation is an ordinary encrypted chat message that holds a random call code (V voice, W video).
"""
import hashlib
import io
import os
import re
import threading
import time
import urllib.parse
import webbrowser
import wx
import gui
import addonHandler
from logHandler import log
from . import sounds, voice, recorder, video as camera
from .uihelp import speak, confirm, ask_text

addonHandler.initTranslation()

BASE = "https://p2p.mirotalk.com/join"
# Only what chatZone itself makes is treated as a call.
VIDEO_RE = re.compile(re.escape(BASE) + r"\?room=(chatzone-[0-9a-f]{32})&video=1(?![\w&=])")
VOICE_RE = re.compile(r" ?Call code: V([0-9a-f]{32})\b")
LIVE_RE = re.compile(r" ?Call code: W([0-9a-f]{32})\b")

ROOM_RE = re.compile(r" ?Room code: R([0-9a-f]{32})\b")

_window = None
_ringing = None


def find(text):
	"""("voice", secret), ("live", secret), ("video", browser room) or None."""
	for kind, pattern in (("voice", VOICE_RE), ("live", LIVE_RE), ("room", ROOM_RE), ("video", VIDEO_RE)):
		m = pattern.search(text or "")
		if m:
			return kind, m.group(1)
	return None


# Sent as is by every version of chatZone, so it must not be translated.
DECLINED = "I declined your voice call."


def declined(ctrl, chat):
	"""The friend we are calling pressed Decline: end our side too."""
	window = _window
	if not window or chat["type"] != "dm" or not window.rec or window.rec.get("chat") != chat["id"] or not window.rec.get("out"):
		return False
	window.rec["status"] = "declined"
	end()
	speak(_("%s rejected your call") % ctrl.engine.chat_title(chat))
	message_box = _("%s rejected your call") % ctrl.engine.chat_title(chat)
	wx.CallAfter(gui.messageBox, message_box, _("Call rejected"), wx.OK)
	return True


def clean(text):
	"""The message without the call code, for reading aloud."""
	return ROOM_RE.sub("", LIVE_RE.sub("", VOICE_RE.sub("", text or "")))


def history(ctrl):
	"""The call log, newest last."""
	return ctrl.engine.d.setdefault("calls", [])


def record(ctrl, chat, video, out, status, mid=None):
	list_ = history(ctrl)
	if mid:
		for r in list_:
			if r.get("mid") == mid:
				return None
	rec = {"chat": chat["id"], "name": ctrl.engine.chat_title(chat), "ts": time.time(), "video": video, "out": out,
		"status": status, "seconds": 0, "seen": status != "missed", "mid": mid}
	list_.append(rec)
	del list_[:-200]
	saved(ctrl)
	return rec


def saved(ctrl):
	ctrl.engine.touch()
	if ctrl.main:
		ctrl.main.refresh()


def in_call():
	return _window is not None


class CallWindow(wx.Dialog):
	def __init__(self, ctrl, secret, title, echo=False, video=False, rec=None, max_people=voice.MAX_PEOPLE):
		super().__init__(gui.mainFrame, title=_("Test call") if echo else (_("Video call: %s") if video else _("Voice call: %s")) % title)
		self.echo, self.video = echo, video
		self.ctrl, self.rec = ctrl, rec
		self.secret = secret
		self.ticks = 0
		self.cam = None
		self.busy = self.decoding = False
		self.camera_line = ""
		self.pictures_from = set()
		self.dark_said = 0
		self.call = voice.Call(secret, ctrl.engine.d["acct"].get("name") or ctrl.engine.me, self.onEvent, echo, self.onPicture, max_people)
		self.sharing = self.sending_screen = False
		self.started = time.time()
		self.connected_at = None
		s = wx.BoxSizer(wx.VERTICAL)
		s.Add(wx.StaticText(self, label=_("Call &status:")), 0, wx.ALL, 8)
		self.status = wx.TextCtrl(self, value=_("Test call. Speak, and you should hear yourself a moment later.") if echo else _("Calling. Waiting for others to join."),
			style=wx.TE_READONLY | wx.TE_MULTILINE, size=(420, 90))
		s.Add(self.status, 0, wx.EXPAND | wx.ALL, 8)
		self.muteBtn = wx.Button(self, label=_("&Mute my microphone"))
		self.hangBtn = wx.Button(self, wx.ID_CANCEL, _("&Hang up"))
		buttons = [self.muteBtn, self.hangBtn]
		if not echo:
			self.shareBtn = wx.Button(self, label=_("&Share my screen"))
			self.shareBtn.Bind(wx.EVT_BUTTON, lambda ev: self.toggle_share())
			buttons.insert(1, self.shareBtn)
		if video:
			self.camBtn = wx.Button(self, label=_("Turn my &camera off"))
			self.camBtn.Bind(wx.EVT_BUTTON, lambda ev: self.toggle_camera())
			buttons.insert(1, self.camBtn)
		if not echo:
			self.recBtn = wx.Button(self, label=_("Start r&ecording"))
			self.recBtn.Bind(wx.EVT_BUTTON, lambda ev: self.toggle_record())
			addBtn = wx.Button(self, label=_("Add a &friend"))
			addBtn.Bind(wx.EVT_BUTTON, lambda ev: self.invite())
			buttons[-1:-1] = [self.recBtn, addBtn]
		for b in buttons:
			s.Add(b, 0, wx.EXPAND | wx.ALL, 8)
		if video:
			self.picture = wx.StaticBitmap(self, size=(360, 270))
			s.Add(self.picture, 0, wx.ALIGN_CENTER | wx.ALL, 8)
		self.SetSizerAndFit(s)
		self.CentreOnScreen()
		self.muteBtn.Bind(wx.EVT_BUTTON, lambda ev: self.mute())
		self.hangBtn.Bind(wx.EVT_BUTTON, lambda ev: end())
		self.Bind(wx.EVT_CLOSE, lambda ev: end())
		self.timer = wx.Timer(self)
		self.Bind(wx.EVT_TIMER, lambda ev: (self.update(), self.sharing and self.send_screen()), self.timer)
		self.timer.Start(1000)

	def toggle_record(self):
		if self.call.recorder:
			self.save_recording()
			self.recBtn.SetLabel(_("Start r&ecording"))
			self.call.send_text(_("stopped recording"), voice.NOTE)
		elif confirm(_("Record this call? The others will be told that you are recording."), _("Record call")):
			self.call.recorder = recorder.Recorder(voice.RATE)
			self.recBtn.SetLabel(_("Stop r&ecording"))
			self.call.send_text(_("is recording this call"), voice.NOTE)
			speak(_("Recording started"))

	def save_recording(self):
		made, self.call.recorder = self.call.recorder, None
		if not made:
			return
		try:
			path = made.save()
			speak(_("Recording saved in Documents, chatZone recordings") if path else _("Nothing was recorded"))
		except Exception:
			log.error("chatZone: recording", exc_info=True)
			speak(_("The recording could not be saved"))

	def invite(self):
		from .ui import pick_chat
		chat = pick_chat(self.ctrl.engine, _("Add a friend"))
		if not chat or not self:
			return
		code = "Call code: %s%s" % ("W" if self.video else "V", self.secret)
		error = self.ctrl.engine.send_text(chat, _("Join my call. %s") % code)
		speak(error or _("Invitation sent"))

	# ---- camera
	def open_camera(self):
		try:
			self.cam = camera.Camera(self.GetHandle())
		except Exception as e:
			log.error("chatZone: camera", exc_info=True)
			self.camera_problem(str(e))
			return
		self.camera_line = _("Your camera is on.")
		self.camBtn.SetLabel(_("Turn my &camera off"))
		speak(self.camera_line)
		self.camTimer = wx.Timer(self)
		self.Bind(wx.EVT_TIMER, lambda ev: self.capture(), self.camTimer)
		self.camTimer.Start(700)

	def camera_problem(self, why):
		self.close_camera()
		self.camera_line = _("Your camera is not working, so only your voice is sent. %s") % why
		self.camBtn.SetLabel(_("Turn my &camera on"))
		self.status.SetValue(self.camera_line)
		speak(self.camera_line)

	def close_camera(self):
		if self.cam:
			self.camTimer.Stop()
			self.cam.close()
			self.cam = None

	def toggle_camera(self):
		if not self.cam:
			return self.open_camera()
		self.close_camera()
		self.camera_line = _("Your camera is off.")
		self.camBtn.SetLabel(_("Turn my &camera on"))
		speak(self.camera_line)

	def capture(self):
		if self.busy or not self.cam:
			return
		raw = self.cam.grab()
		if not raw:
			self.misses = getattr(self, "misses", 0) + 1
			if self.misses > 8:
				self.camera_problem(_("It gives no picture."))
			return
		self.misses = 0
		self.busy = True
		form = (self.cam.width, self.cam.height, self.cam.bits, self.cam.compression)

		def work():
			try:
				made, error = camera.to_rgb(raw, *form), None
			except Exception as e:
				made, error = None, str(e)
			wx.CallAfter(self.send_picture, made, error)
		threading.Thread(target=work, daemon=True).start()

	def send_picture(self, made, error):
		"""Back on the main thread: compress the picture and send it."""
		if not self or not self.cam:
			return
		if error:
			self.busy = False
			return self.camera_problem(error)
		quiet = wx.LogNull()
		if made[0] == "jpeg":
			image = wx.Image(io.BytesIO(made[1]), wx.BITMAP_TYPE_JPEG)
			if image.IsOk() and image.GetWidth() > 320:
				image = image.Scale(240, 240 * image.GetHeight() // image.GetWidth())
		else:
			image = wx.Image(made[1], made[2], made[3])
			sample = made[3][::97]
			if sample and sum(sample) / len(sample) < 35 and time.time() - self.dark_said > 30:
				self.dark_said = time.time()
				speak(_("Your camera picture is very dark."))
		if not image.IsOk():
			self.busy = False
			return
		image.SetOption(wx.IMAGE_OPTION_QUALITY, 45)
		out = io.BytesIO()
		image.SaveFile(out, wx.BITMAP_TYPE_JPEG)

		if self.echo:
			# Test call: show your own picture here; nothing is sent.
			self.busy = False
			return self.show_picture(_("you"), out.getvalue())

		def send():
			try:
				self.call.send_video(out.getvalue())
			except Exception:
				log.debugWarning("chatZone: picture not sent", exc_info=True)
			finally:
				self.busy = False
		threading.Thread(target=send, daemon=True).start()

	def onPicture(self, name, data):
		"""Called from network threads. Pictures that arrive while one is being shown are skipped."""
		if self.decoding:
			return
		self.decoding = True
		wx.CallAfter(self.show_picture, name, data)

	def show_picture(self, name, data):
		if not self:
			return
		self.decoding = False
		if not hasattr(self, "picture"):
			self.picture = wx.StaticBitmap(self, size=(360, 270))
			self.GetSizer().Add(self.picture, 0, wx.ALIGN_CENTER | wx.ALL, 8)
			self.Fit()
		quiet = wx.LogNull()
		image = wx.Image(io.BytesIO(data), wx.BITMAP_TYPE_JPEG)
		if not image.IsOk():
			return
		self.picture.SetBitmap(wx.Bitmap(image.Scale(360, 360 * image.GetHeight() // image.GetWidth())))
		if name not in self.pictures_from:
			self.pictures_from.add(name)
			speak(_("Video from %s is showing") % name)

	def toggle_share(self):
		if not self.sharing and not confirm(_("Share your whole screen? Others will see passwords and messages that are on it."), _("Share screen")):
			return
		self.sharing = not self.sharing
		self.shareBtn.SetLabel(_("Stop &sharing my screen") if self.sharing else _("&Share my screen"))
		speak(_("You are sharing your screen") if self.sharing else _("Screen sharing stopped"))

	def send_screen(self):
		if self.sending_screen:
			return
		w, h = wx.GetDisplaySize()
		bitmap = wx.Bitmap(w, h)
		memory = wx.MemoryDC(bitmap)
		memory.Blit(0, 0, w, h, wx.ScreenDC(), 0, 0)
		memory.SelectObject(wx.NullBitmap)
		image = bitmap.ConvertToImage().Scale(800, 800 * h // w, wx.IMAGE_QUALITY_HIGH)
		for quality in (60, 45, 30, 15):
			image.SetOption(wx.IMAGE_OPTION_QUALITY, quality)
			out = io.BytesIO()
			image.SaveFile(out, wx.BITMAP_TYPE_JPEG)
			if len(out.getvalue()) <= 60000:
				break
		self.sending_screen = True

		def send():
			try:
				self.call.send_video(out.getvalue())
			finally:
				self.sending_screen = False
		threading.Thread(target=send, daemon=True).start()

	def mute(self):
		self.call.muted = not self.call.muted
		self.muteBtn.SetLabel(_("Un&mute my microphone") if self.call.muted else _("&Mute my microphone"))
		speak(_("Microphone off") if self.call.muted else _("Microphone on"))

	def onEvent(self, kind, name):
		"""Called from network threads."""
		def show():
			if not self:
				return
			if kind == "ended":
				if isinstance(self, RoomWindow):
					forget_room(self.ctrl, self.room_name)
				end()
				return speak(_("%s deleted this audio room.") % name)
			if kind in ("text", "note"):
				who, text = name
				if kind == "text":
					self.add_text(who, text)
				else:
					speak("%s %s" % (who, text))
				return
			if kind == "joined":
				if self.call.recorder:
					self.call.send_text(_("is recording this call"), voice.NOTE)
				sounds.play("online", force=True)
				speak(_("%s joined the call") % name)
			elif kind == "left":
				sounds.play("offline", force=True)
				speak(_("%s left the call") % name)
			else:
				log.error("chatZone: call sound: %s" % name)
			self.update()
		wx.CallAfter(show)

	def add_text(self, who, text):
		pass

	def test_result(self):
		"""What the test has shown so far."""
		seconds = time.time() - self.started
		if self.call.returned:
			return _("The test works: your voice went to the server and came back.")
		if seconds > 8 and not self.call.connected():
			return _("The call server cannot be reached. Check the internet.")
		if seconds > 8 and not self.call.sent:
			return _("No sound from the microphone. Speak louder, or check the microphone in Windows.")
		if seconds > 12:
			return _("Your voice was sent but did not come back.")
		return ""

	def update(self):
		if self.echo:
			text = self.test_result()
			if text and text != self.status.GetValue():
				self.status.SetValue(text)
				speak(text)
			return
		names = self.call.names()
		# Ringing sound while an outgoing call waits for an answer.
		if self.rec and self.rec["out"] and not self.connected_at and not names and time.time() - self.started < 60:
			if self.ticks % 3 == 0:
				sounds.play_ringback()
			self.ticks += 1
		if names:
			if self.rec:
				self.rec["status"] = "answered"
			self.connected_at = self.connected_at or time.time()
			seconds = int(time.time() - self.connected_at)
			text = _("In the call with: %s\nTime: %d:%02d") % (", ".join(names), seconds // 60, seconds % 60)
		elif self.connected_at:
			text = _("Nobody else is in the call now.")
		elif time.time() - self.started > 60:
			text = _("No answer yet.")
		else:
			return
		if self.camera_line:
			text += "\n" + self.camera_line
		# Do not disturb the reader while the box has the focus and only the clock moved.
		if self.status.GetValue().split("\n")[0] != text.split("\n")[0] or not self.status.HasFocus():
			self.status.SetValue(text)


class RoomWindow(CallWindow):
	"""A room where friends talk, show video and type messages together."""

	def __init__(self, ctrl, secret, title):
		super().__init__(ctrl, secret, title, video=True, max_people=16)
		self.room_name = title
		self.SetTitle(_("Audio chat room: %s") % title)
		self.status.SetValue(_("You are in the room. Waiting for friends."))
		self.camBtn.SetLabel(_("Turn my &camera on"))
		s = self.GetSizer()
		s.Add(wx.StaticText(self, label=_("Room mess&ages:")), 0, wx.ALL, 4)
		self.log = wx.ListBox(self, size=(420, 120))
		s.Add(self.log, 0, wx.EXPAND | wx.ALL, 4)
		s.Add(wx.StaticText(self, label=_("&Type a message (Enter to send):")), 0, wx.ALL, 4)
		self.input = wx.TextCtrl(self, style=wx.TE_PROCESS_ENTER)
		s.Add(self.input, 0, wx.EXPAND | wx.ALL, 4)
		deleteBtn = wx.Button(self, label=_("De&lete this room"))
		deleteBtn.Bind(wx.EVT_BUTTON, lambda ev: self.delete_room())
		s.Add(deleteBtn, 0, wx.EXPAND | wx.ALL, 8)
		self.input.Bind(wx.EVT_TEXT_ENTER, lambda ev: self.send_message())
		self.SetSizerAndFit(s)

	def delete_room(self):
		if confirm(_("Delete this room? Everyone in it will be removed."), _("Delete room")):
			self.call.end_room()
			forget_room(self.ctrl, self.room_name)
			end()
			speak(_("Room deleted"))

	def send_message(self):
		text = self.input.GetValue().strip()
		if text:
			self.call.send_text(text)
			self.input.SetValue("")
			self.add_text(_("You"), text)

	def add_text(self, who, text):
		self.log.Append("%s: %s" % (who, text))
		sounds.play("receive")
		speak("%s: %s" % (who, text))

	def invite(self):
		from .ui import pick_chat
		chat = pick_chat(self.ctrl.engine, _("Invite to room"))
		if not chat or not self:
			return
		error = self.ctrl.engine.send_text(chat, _('Join my audio chat room "%s". Room code: R%s') % (self.room_name, self.secret))
		speak(error or _("Invitation sent"))


def enter_room(ctrl, name, secret):
	rooms = ctrl.engine.d.setdefault("rooms", {})
	if join_voice(ctrl, secret, name, video=True, room=True):
		rooms[name] = secret
		ctrl.engine.touch()


def forget_room(ctrl, name):
	ctrl.engine.d.get("rooms", {}).pop(name, None)
	ctrl.engine.touch()


def new_room(ctrl):
	name = ask_text(_("Room name. Friends who type the same name and password meet in the same room."), _("Audio chat room"))
	if not name:
		return
	password = ask_text(_("Room password (use one that is hard to guess):"), _("Audio chat room"))
	if not password:
		return
	secret = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), ("chatZone room|" + name.lower()).encode("utf-8"), 100000)[:16].hex()
	enter_room(ctrl, name, secret)


def join_voice(ctrl, secret, title, echo=False, video=False, rec=None, room=False):
	global _window
	if _window:
		speak(_("You are already in a call. Hang up first."))
		_window.Raise()
		return False
	window = RoomWindow(ctrl, secret, title) if room else CallWindow(ctrl, secret, title, echo, video, rec)
	try:
		window.call.start()
	except Exception as e:
		log.error("chatZone: call could not start", exc_info=True)
		window.call.stop()
		window.timer.Stop()
		window.Destroy()
		sounds.play("error")
		speak(str(e))
		return False
	_window = window
	gui.mainFrame.prePopup()
	window.Show()
	window.Raise()
	gui.mainFrame.postPopup()
	window.muteBtn.SetFocus()
	if video and not room:
		window.open_camera()
	return True


def test(ctrl, video=False):
	"""Call yourself, to check the microphone, speaker and server."""
	if confirm(_("Start a test call? Use headphones. You will hear your own voice after about a second. In a video test, your camera picture is also shown to you."), _("Test call")):
		join_voice(ctrl, os.urandom(16).hex(), "", echo=True, video=video)


def end():
	"""Hangs up, and stops any ringing."""
	global _window
	stop_ringing()
	window, _window = _window, None
	if window:
		window.timer.Stop()
		if window.rec:
			if window.connected_at:
				window.rec["seconds"] = int(time.time() - window.connected_at)
			saved(window.ctrl)
		window.close_camera()
		window.save_recording()
		window.call.stop()
		window.Destroy()
		sounds.play("close")
		speak(_("Call ended"))


def bring_to_front(window):
	"""Windows keeps a background program behind the others, unless a key was just pressed. So press Alt."""
	try:
		import ctypes
		user = ctypes.windll.user32
		user.keybd_event(0x12, 0, 0, 0)
		user.SetForegroundWindow(window.GetHandle())
		user.keybd_event(0x12, 0, 2, 0)
	except Exception:
		log.debugWarning("chatZone: could not bring the call to the front", exc_info=True)


class Ringing(wx.Dialog):
	def __init__(self, ctrl, secret, title, video=False, chat=None, rec=None):
		super().__init__(gui.mainFrame, title=_("%s is calling") % title, style=wx.DEFAULT_DIALOG_STYLE | wx.STAY_ON_TOP)
		self.ring_name = chat.get("ring") if chat else None
		s = wx.BoxSizer(wx.VERTICAL)
		s.Add(wx.StaticText(self, label=(_("Video call from %s. Answering turns your camera on.") if video else _("Voice call from %s")) % title), 0, wx.ALL, 12)
		answer = wx.Button(self, label=_("&Answer"))
		decline = wx.Button(self, wx.ID_CANCEL, _("&Decline"))
		s.Add(answer, 0, wx.EXPAND | wx.ALL, 8)
		s.Add(decline, 0, wx.EXPAND | wx.ALL, 8)
		busy = wx.Button(self, label=_("Decline and send \"I will call &later\""))
		s.Add(busy, 0, wx.EXPAND | wx.ALL, 8)

		def mark(status):
			if rec:
				rec["status"], rec["seen"] = status, True
				saved(ctrl)
		self.mark = mark

		def reject():
			mark("declined")
			stop_ringing()
			if chat and chat["type"] == "dm":
				ctrl.engine.send_text(chat, DECLINED)

		def later():
			reject()
			error = ctrl.engine.send_text(chat, _("I am busy now. I will call you later."))
			speak(error or _("Call declined, message sent"))
		self.reject = reject
		busy.Bind(wx.EVT_BUTTON, lambda ev: later())
		self.SetSizerAndFit(s)
		self.CentreOnScreen()
		self.accept = lambda: (mark("answered"), stop_ringing(), join_voice(ctrl, secret, title, video=video, rec=rec))
		answer.Bind(wx.EVT_BUTTON, lambda ev: self.accept())
		decline.Bind(wx.EVT_BUTTON, lambda ev: reject())
		self.Bind(wx.EVT_CLOSE, lambda ev: reject())
		self.left = 20
		self.title_text = title
		self.timer = wx.Timer(self)
		self.Bind(wx.EVT_TIMER, lambda ev: self.ring(), self.timer)
		self.timer.Start(3000)
		gui.mainFrame.prePopup()
		self.Show()
		self.Raise()
		gui.mainFrame.postPopup()
		bring_to_front(self)
		answer.SetFocus()
		sounds.play_ring(self.ring_name)
		self.announce()
		try:
			from . import toast
			toast.show("chatZone", self.GetTitle() + ". " + _("Press NVDA+Alt+A to answer."), tone=False)
		except Exception:
			log.debugWarning("chatZone: call notification failed", exc_info=True)

	def announce(self):
		speak(_("%s is calling. Press NVDA+Alt+A to answer, or NVDA+Alt+D to decline.") % self.title_text)

	def ring(self):
		self.left -= 1
		if self.left <= 0:
			speak(_("Missed call. It is in the chat."))
			stop_ringing()
		else:
			sounds.play_ring(self.ring_name)
			if self.left % 4 == 0:
				self.announce()


def answer():
	"""NVDA+Alt+A, from any program."""
	if _ringing:
		_ringing.accept()
		if _window:
			bring_to_front(_window)
			_window.muteBtn.SetFocus()
	elif _window:
		bring_to_front(_window)
	else:
		speak(_("Nobody is calling."))


def hang_up():
	"""NVDA+Alt+D, from any program."""
	if _ringing:
		_ringing.reject()
		speak(_("Call declined"))
	elif _window:
		end()
	else:
		speak(_("There is no call."))


def stop_ringing():
	global _ringing
	window, _ringing = _ringing, None
	if window:
		window.timer.Stop()
		window.Destroy()


def incoming(ctrl, chat, msg):
	"""A call invitation has just arrived."""
	global _ringing
	call = find(msg.get("x"))
	if not call or msg.get("own") or call[0] == "room":
		return False
	video = call[0] != "voice"
	if abs(time.time() - msg.get("ts", 0)) > 120:
		record(ctrl, chat, video, False, "missed", msg.get("id"))
		return False
	rec = record(ctrl, chat, video, False, "missed", msg.get("id"))
	if call[0] in ("voice", "live") and not _window and not _ringing:
		_ringing = Ringing(ctrl, call[1], ctrl.engine.chat_title(chat), call[0] == "live", chat, rec)
	else:
		sounds.play("reminder", force=True)
		speak(_("%s is calling while you are busy. The invitation is in the chat.") % ctrl.engine.chat_title(chat))
	return True


def open_room(ctrl, room):
	query = {"room": room, "name": ctrl.engine.me, "audio": 1, "video": 1, "screen": 0, "notify": 0}
	webbrowser.open(BASE + "?" + urllib.parse.urlencode(query))
	speak(_("The video call is opening in your web browser. Allow the camera and microphone if it asks."))


def start(ctrl, chat, video):
	e = ctrl.engine
	if chat["type"] == "broadcast":
		speak(_("Calls work with a friend or a group, not a broadcast list."))
		return
	if _window:
		speak(_("You are already in a call. Hang up first."))
		return
	kind = _("video call") if video else _("voice call")
	if not confirm(_("Start a %s with %s?") % (kind, e.chat_title(chat)), _("Call")):
		return
	secret = os.urandom(16).hex()
	code = "Call code: %s%s" % ("W" if video else "V", secret)
	error = e.send_text(chat, _("I am starting a %s. %s") % (kind, code))
	if error:
		sounds.play("error")
		speak(error)
	else:
		join_voice(ctrl, secret, e.chat_title(chat), video=video, rec=record(ctrl, chat, video, True, "no answer"))


def join(ctrl, chat, message):
	call = find(message.get("x", ""))
	if not call:
		return
	if call[0] == "room":
		m = re.search(r'room "(.*?)"', message["x"])
		enter_room(ctrl, m.group(1) if m else ctrl.engine.chat_title(chat), call[1])
	elif call[0] == "voice":
		stop_ringing()
		join_voice(ctrl, call[1], ctrl.engine.chat_title(chat))
	elif call[0] == "live":
		if confirm(_("Join this video call? Your camera and microphone will be used."), _("Call")):
			stop_ringing()
			join_voice(ctrl, call[1], ctrl.engine.chat_title(chat), video=True)
	elif confirm(_("Join this video call? Your camera and microphone will be used."), _("Call")):
		open_room(ctrl, call[1])
