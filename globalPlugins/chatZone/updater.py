# -*- coding: UTF-8 -*-
"""Check GitHub for a newer chatZone release, download it and open NVDA's installer."""
import hashlib
import json
import os
import re
import tempfile
import threading
import urllib.request

import wx
import addonHandler
import globalVars
import gui
import ui
from logHandler import log

# Every published release (including pre-releases) with a .nvda-addon file counts.
REPO = "rithishwaran03/chatZone"
# Releases before this date used the old version numbers (up to 1.5), so they are not updates.
SINCE = "2026-12-29"
CONFIG_FILE = os.path.join(globalVars.appArgs.configPath, "chatZoneUpdate.json")
LATEST = "You are using the latest version of chatZone. No update is available."
STARTUP_DELAY_MS = 20000

_busy = [False]
_timer = [None]


def auto_enabled():
	try:
		with open(CONFIG_FILE, "r", encoding="utf-8") as f:
			return bool(json.load(f).get("auto", False))
	except Exception:
		return False


def set_auto(value):
	try:
		with open(CONFIG_FILE, "w", encoding="utf-8") as f:
			json.dump({"auto": bool(value)}, f)
	except Exception:
		log.error("chatZone: could not save the update setting", exc_info=True)


def version(text):
	"""Version numbers as a tuple, so that 1.10 is newer than 1.9 and 1.7.0 equals 1.7."""
	numbers = [int(x) for x in re.findall(r"\d+", text)]
	while numbers and numbers[-1] == 0:
		numbers.pop()
	return tuple(numbers)


def open_url(url):
	req = urllib.request.Request(url, headers={"User-Agent": "chatZone"})
	return urllib.request.urlopen(req, timeout=60)


def latest():
	"""(version text, download url, sha256 or None) of the highest release, or None."""
	with open_url("https://api.github.com/repos/%s/releases?per_page=30" % REPO) as r:
		releases = json.loads(r.read())
	found = []
	for release in releases:
		if release.get("draft") or (release.get("published_at") or "") < SINCE:
			continue
		for a in release.get("assets", []):
			if a["name"].lower().endswith(".nvda-addon"):
				# Use the tag; if the tag has no number, use the file name.
				name = release["tag_name"] if version(release["tag_name"]) else a["name"]
				digest = a.get("digest") or ""
				found.append((name, a["browser_download_url"], digest[7:] if digest.startswith("sha256:") else None))
				break
	return max(found, key=lambda x: version(x[0])) if found else None


def download(url, digest):
	path = os.path.join(tempfile.mkdtemp(), "chatZone-update.nvda-addon")
	h = hashlib.sha256()
	with open_url(url) as r, open(path, "wb") as f:
		while True:
			block = r.read(262144)
			if not block:
				break
			h.update(block)
			f.write(block)
	if digest and h.hexdigest() != digest:
		os.remove(path)
		raise RuntimeError("The downloaded file is damaged")
	return path


def _background(work, done):
	def run():
		try:
			result, error = work(), None
		except Exception as e:
			log.debugWarning("chatZone: update", exc_info=True)
			result, error = None, str(e)
		wx.CallAfter(done, result, error)

	threading.Thread(target=run, daemon=True).start()


def _box(text, style=wx.OK | wx.ICON_INFORMATION):
	return gui.messageBox(text, "chatZone update", style)


def check(button=None, quiet=False):
	"""quiet=True is the check at NVDA start: it speaks up only when there is an update."""
	if _busy[0]:
		if not quiet:
			ui.message("chatZone is already checking for updates")
		return
	_busy[0] = True

	def finish():
		_busy[0] = False
		if button:  # False once the settings dialog has closed
			button.Enable()

	def checked(result, error):
		try:
			if error:
				if not quiet:
					_box("Could not check for updates. %s" % error, wx.OK | wx.ICON_ERROR)
				return finish()
			current = addonHandler.getCodeAddon().manifest["version"]
			if not result or version(result[0]) <= version(current):
				if not quiet:
					_box(LATEST)
				return finish()
			new, url, digest = result
			text = "chatZone version %s is available. You have version %s. Do you want to download and install it?" % (new.lstrip("vV"), current)
			if _box(text, wx.YES_NO | wx.ICON_QUESTION) != wx.YES:
				return finish()
			ui.message("Downloading the chatZone update. Please wait.")
			_background(lambda: download(url, digest), saved)
		except Exception:
			log.error("chatZone: update check failed", exc_info=True)
			finish()

	def saved(path, error):
		finish()
		if error:
			return _box("The download failed. %s" % error, wx.OK | wx.ICON_ERROR)
		try:
			os.startfile(path)  # NVDA asks for confirmation and installs.
		except OSError as e:
			_box("The update was downloaded but could not be opened. Install it from this file: %s\n%s" % (path, e), wx.OK | wx.ICON_ERROR)

	if button:
		button.Disable()
	_background(latest, checked)


def start():
	"""Called when NVDA starts."""
	if globalVars.appArgs.secure or not auto_enabled():
		return
	_timer[0] = wx.CallLater(STARTUP_DELAY_MS, check, quiet=True)


def stop():
	if _timer[0]:
		_timer[0].Stop()
		_timer[0] = None
