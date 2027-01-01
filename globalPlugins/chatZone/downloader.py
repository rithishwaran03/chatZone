# -*- coding: UTF-8 -*-
"""Video and audio downloader for chatZone, built on yt-dlp."""
import hashlib
import json
import os
import re
import subprocess
import threading
import urllib.request
import zipfile

import wx
import addonHandler
import config
import globalVars
import gui
import tones
import ui
from logHandler import log

addonHandler.initTranslation()

VQ = [("best", "Best"), ("2160", "2160p"), ("1440", "1440p"), ("1080", "1080p"), ("720", "720p"), ("480", "480p"), ("360", "360p"), ("240", "240p"), ("144", "144p")]
VF = ["mp4", "mkv", "webm"]
AF = ["mp3", "m4a", "opus", "flac", "wav"]
AQ = ["320", "256", "192", "128", "96", "64"]
ALL = [("ask", "Ask every time"), ("video", "Always video"), ("audio", "Always audio")]
LOSSLESS = ("flac", "wav")

config.conf.spec["chatZoneDownloader"] = {
	"vq": 'string(default="720")', "vf": 'string(default="mp4")',
	"af": 'string(default="mp3")', "aq": 'string(default="192")',
	"all": 'string(default="ask")', "folder": 'string(default="")',
	"subfolder": "boolean(default=True)", "number": "boolean(default=False)",
	"skip": "boolean(default=False)", "meta": "boolean(default=True)",
	"subs": "boolean(default=False)", "sublang": 'string(default="ta,en")',
	"progress": "boolean(default=True)", "limit": "integer(default=0, min=0)",
}


def conf():
	return config.conf["chatZoneDownloader"]


def folder():
	return conf()["folder"] or os.path.join(os.path.expanduser("~"), "Downloads", "chatZone", "Media")


def toolsDir():
	return os.path.join(globalVars.appArgs.configPath, "chatZone_tools")


def tool(name):
	return os.path.join(toolsDir(), name)


def say(text):
	wx.CallAfter(ui.message, text)


# ---------- components ----------
GH = "https://github.com/"
YT = GH + "yt-dlp/yt-dlp/releases/latest/download/"
FF = GH + "yt-dlp/FFmpeg-Builds/releases/latest/download/"
FFZIP = "ffmpeg-master-latest-win64-gpl.zip"
DENO = GH + "denoland/deno/releases/latest/download/deno-x86_64-pc-windows-msvc.zip"


def fetch(url, path=None):
	req = urllib.request.Request(url, headers={"User-Agent": "chatZone"})
	with urllib.request.urlopen(req, timeout=60) as r:
		if path is None:
			return r.read()
		h, done, last = hashlib.sha256(), 0, 0
		total = int(r.headers.get("Content-Length") or 0)
		with open(path, "wb") as f:
			while True:
				block = r.read(262144)
				if not block:
					break
				f.write(block)
				h.update(block)
				done += len(block)
				pct = done * 100 // total if total else 0
				if pct >= last + 25:
					last = pct - pct % 25
					say("%d percent" % last)
		return h.hexdigest()


def fetchChecked(url, path, sums, name):
	"""Download url to path and compare it with the publisher's SHA-256 list."""
	part = path + ".part"
	got = fetch(url, part)
	text = fetch(sums).decode("utf-8", "replace")
	lines = [x for x in text.splitlines() if name is None or x.strip().endswith(name)]
	found = re.search(r"\b[0-9a-fA-F]{64}\b", "\n".join(lines))
	if not found or found.group(0).lower() != got:
		os.remove(part)
		raise RuntimeError("Checksum failed for %s" % os.path.basename(path))
	os.replace(part, path)


def unzipOnly(archive, names):
	with zipfile.ZipFile(archive) as z:
		for member in z.namelist():
			base = member.rsplit("/", 1)[-1]
			if base in names:
				with z.open(member) as src, open(tool(base), "wb") as dst:
					while True:
						block = src.read(1048576)
						if not block:
							break
						dst.write(block)
	os.remove(archive)


def ensureTools(updateYtdlp=False):
	os.makedirs(toolsDir(), exist_ok=True)
	if updateYtdlp or not os.path.isfile(tool("yt-dlp.exe")):
		say("Downloading yt-dlp")
		fetchChecked(YT + "yt-dlp.exe", tool("yt-dlp.exe"), YT + "SHA2-256SUMS", " yt-dlp.exe")
	if not (os.path.isfile(tool("ffmpeg.exe")) and os.path.isfile(tool("ffprobe.exe"))):
		say("Downloading ffmpeg. This is large and needed only once")
		fetchChecked(FF + FFZIP, tool("ffmpeg.zip"), FF + "checksums.sha256", FFZIP)
		unzipOnly(tool("ffmpeg.zip"), ("ffmpeg.exe", "ffprobe.exe"))
	if not os.path.isfile(tool("deno.exe")):
		say("Downloading deno, needed for YouTube")
		fetchChecked(DENO, tool("deno.zip"), DENO + ".sha256sum", None)
		unzipOnly(tool("deno.zip"), ("deno.exe",))


# ---------- yt-dlp ----------
def baseArgs():
	return [tool("yt-dlp.exe"), "--ignore-config", "--encoding", "utf-8", "--js-runtimes", "deno:" + tool("deno.exe")]


def startProcess(args):
	return subprocess.Popen(
		args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
		encoding="utf-8", errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
	)


def getList(url):
	"""Return (playlist title, [(title, url)])."""
	p = subprocess.run(
		baseArgs() + ["--flat-playlist", "-J", "--no-warnings", "--", url],
		capture_output=True, encoding="utf-8", errors="replace", timeout=300,
		creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
	)
	if p.returncode != 0:
		raise RuntimeError(p.stderr.strip()[-600:])
	info = json.loads(p.stdout)
	if "entries" not in info:
		return "", [(info.get("title") or url, url)]
	items = []
	for e in info["entries"]:
		link = e and (e.get("url") or e.get("webpage_url"))
		if link:
			items.append((e.get("title") or link, link))
	return info.get("title") or "Playlist", items


def cleanName(name):
	return re.sub(r'[<>:"/\\|?*%\x00-\x1f]', "_", name).strip(" .")[:80] or "Playlist"


def downloadArgs(url, kind, opts, number=None, playlist="", start="", end=""):
	out = folder()
	if playlist and opts["subfolder"]:
		out = os.path.join(out, cleanName(playlist))
	name = "%(title)s.%(ext)s"
	if number and opts["number"]:
		name = "%03d - %s" % (number, name)
	args = baseArgs() + [
		"--no-playlist", "--newline", "--progress", "--windows-filenames", "--trim-filenames", "150",
		"--progress-template", "download:PCT %(progress._percent_str)s",
		"--ffmpeg-location", toolsDir(), "-P", out, "-o", name,
	]
	if kind == "audio":
		container = opts["af"]
		args += ["-f", "ba/b", "-x", "--audio-format", container]
		if container not in LOSSLESS:
			args += ["--audio-quality", opts["aq"] + "K"]
	else:
		container = opts["vf"]
		res = "res" if opts["vq"] == "best" else "res:" + opts["vq"]
		pref = {"mp4": ",vcodec:h264,acodec:aac", "webm": ",ext:webm:webm", "mkv": ""}[container]
		args += ["-f", "bv*+ba/b", "-S", res + pref, "--merge-output-format", container]
		# WebM accepts only some codecs, so it is converted when needed.
		args += ["--recode-video" if container == "webm" else "--remux-video", container]
		if opts["subs"]:
			args += ["--write-subs", "--write-auto-subs", "--sub-langs", opts["sublang"] or "en"]
			args += ["--embed-subs"]
	if opts["meta"]:
		args += ["--embed-metadata"]
		if container not in ("wav", "webm"):
			args += ["--embed-thumbnail"]
	if opts["skip"]:
		args += ["--download-archive", tool("done_%s.txt" % kind)]
	if opts["limit"]:
		args += ["--limit-rate", "%dK" % opts["limit"]]
	if start or end:
		args += ["--download-sections", "*%s-%s" % (start or "0", end or "inf"), "--force-keyframes-at-cuts"]
	return args + ["--", url]


class Manager(object):
	"""One batch at a time. It keeps running when the window is closed."""

	def __init__(self):
		self.busy = False
		self.stop = False
		self.proc = None
		self.status = "No download is running"
		self.failed = []

	def run(self, work):
		if self.busy:
			ui.message("A download is already running")
			return False
		self.busy, self.stop = True, False

		def target():
			try:
				work()
			except Exception as e:
				log.error("chatZone downloader", exc_info=True)
				self.status = "Error: %s" % e
				say(self.status)
			finally:
				self.busy = False

		threading.Thread(target=target, daemon=True).start()
		return True

	def download(self, jobs, kind, playlist, start, end):
		"""jobs is a list of (number, title, url)."""
		opts = dict(conf())

		def work():
			ensureTools()
			self.failed = []
			done = 0
			for i, job in enumerate(jobs, 1):
				if self.stop:
					break
				number, title, url = job
				head = "%d of %d, %s" % (i, len(jobs), title)
				self.status = head
				say("Downloading " + head)
				if self.one(downloadArgs(url, kind, opts, number if playlist else None, playlist, start, end), head, opts):
					done += 1
				elif not self.stop:
					self.failed.append((job, kind, playlist, start, end))
			word = "Cancelled" if self.stop else "Finished"
			self.status = "%s. %d downloaded, %d failed" % (word, done, len(self.failed))
			tones.beep(880, 200)
			say(self.status)

		return self.run(work)

	def one(self, args, head, opts):
		self.proc = startProcess(args)
		last, tail = 0, []
		if self.stop:
			self.cancel()
		for line in self.proc.stdout:
			m = re.match(r"PCT\s+([\d.]+)%", line.strip())
			if not m:
				tail = (tail + [line.strip()])[-8:]
				continue
			pct = int(float(m.group(1)))
			self.status = "%s, %d percent" % (head, pct)
			if pct < last:
				last = 0
			if opts["progress"] and pct >= last + 10:
				last = pct - pct % 10
				wx.CallAfter(tones.beep, 300 + last * 8, 60)
		ok = self.proc.wait() == 0
		if not ok and not self.stop:
			log.warning("chatZone downloader: " + "\n".join(tail))
		return ok

	def cancel(self):
		self.stop = True
		if self.proc and self.proc.poll() is None:
			# /T also ends ffmpeg started by yt-dlp.
			subprocess.run(["taskkill", "/F", "/T", "/PID", str(self.proc.pid)], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


manager = Manager()


class DownloaderDialog(wx.Dialog):
	instance = None

	def __init__(self, parent):
		super().__init__(parent, title="chatZone download", style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
		self.items, self.playlist = [], ""
		s = wx.BoxSizer(wx.VERTICAL)

		def field(label, value=""):
			s.Add(wx.StaticText(self, label=label), 0, wx.ALL, 3)
			c = wx.TextCtrl(self, value=value)
			s.Add(c, 0, wx.EXPAND | wx.ALL, 3)
			return c

		def button(label, handler):
			b = wx.Button(self, label=label)
			b.Bind(wx.EVT_BUTTON, handler)
			s.Add(b, 0, wx.ALL, 3)
			return b

		self.url = field("Video or song &name to search:")
		button("&Search", self.onGet)
		s.Add(wx.StaticText(self, label="&Videos:"), 0, wx.ALL, 3)
		self.list = wx.CheckListBox(self, size=(500, 200))
		s.Add(self.list, 1, wx.EXPAND | wx.ALL, 3)
		button("Check or &uncheck all", self.onToggle)
		def times(label):
			boxes = []
			row = wx.BoxSizer(wx.HORIZONTAL)
			for part, count in (("minutes", 601), ("seconds", 60)):
				row.Add(wx.StaticText(self, label="%s %s:" % (label, part)), 0, wx.ALIGN_CENTER_VERTICAL | wx.ALL, 3)
				box = wx.Choice(self, choices=[str(n) for n in range(count)])
				box.SetSelection(0)
				row.Add(box, 0, wx.ALL, 3)
				boxes.append(box)
			s.Add(row, 0)
			return boxes

		self.start = times("Cut s&tart time,")
		self.end = times("Cut &end time,")
		s.Add(wx.StaticText(self, label="Leave both at 0 to download the full video."), 0, wx.ALL, 3)
		button("Download &selected", lambda e: self.begin(list(self.list.GetCheckedItems())))
		button("Download &all", lambda e: self.begin(list(range(len(self.items))), True))
		button("&Retry failed", self.onRetry)
		button("Cancel do&wnload", lambda e: manager.cancel())
		button("Open &folder", self.onOpen)
		button("U&pdate yt-dlp", self.onUpdate)
		close = wx.Button(self, wx.ID_CANCEL, "&Close")
		s.Add(close, 0, wx.ALL, 3)
		close.Bind(wx.EVT_BUTTON, lambda e: self.Close())
		self.Bind(wx.EVT_CLOSE, self.onClose)
		self.SetSizerAndFit(s)
		self.url.SetFocus()

	def onClose(self, evt):
		DownloaderDialog.instance = None
		self.Destroy()

	def onGet(self, evt):
		words = self.url.GetValue().strip()
		if not words:
			return ui.message("Type a video or song name")
		url = "ytsearch25:" + words

		def work():
			ensureTools()
			say("Searching")
			title, items = getList(url)
			title = words
			wx.CallAfter(self.fill, title, items)

		manager.run(work)

	def fill(self, title, items):
		if not self:
			return
		self.playlist, self.items = title, items
		self.list.Set([t for t, u in items])
		for i in range(len(items)):
			self.list.Check(i)
		if items:
			self.list.SetSelection(0)
			self.list.SetFocus()
		ui.message("%d videos" % len(items))

	def onToggle(self, evt):
		state = len(self.list.GetCheckedItems()) < len(self.items)
		for i in range(len(self.items)):
			self.list.Check(i, state)
		ui.message("All checked" if state else "All unchecked")

	def askKind(self, always=False):
		kind = "ask" if always else conf()["all"]
		if kind in ("video", "audio"):
			return kind
		d = wx.MessageDialog(self, "Download as video or audio?", "chatZone", wx.YES_NO | wx.CANCEL | wx.ICON_QUESTION)
		d.SetYesNoCancelLabels("&Video", "&Audio", "Cancel")
		answer = d.ShowModal()
		d.Destroy()
		return {wx.ID_YES: "video", wx.ID_NO: "audio"}.get(answer)

	def begin(self, indexes, always=False):
		if not indexes:
			return ui.message("Get the list and check at least one video")
		# seconds from the start; 0 means "not cut" at that side
		first, last = (boxes[0].GetSelection() * 60 + boxes[1].GetSelection() for boxes in (self.start, self.end))
		if last and last <= first:
			return ui.message("The end time must be after the start time")
		start, end = ("%d:%02d" % divmod(t, 60) if t else "" for t in (first, last))
		kind = self.askKind(always)
		if kind:
			manager.download([(i + 1, self.items[i][0], self.items[i][1]) for i in indexes], kind, self.playlist, start, end)

	def onRetry(self, evt):
		if not manager.failed:
			return ui.message("Nothing has failed")
		kind, playlist, start, end = manager.failed[0][1:]
		manager.download([f[0] for f in manager.failed], kind, playlist, start, end)

	def onOpen(self, evt):
		os.makedirs(folder(), exist_ok=True)
		os.startfile(folder())

	def onUpdate(self, evt):
		def work():
			ensureTools(updateYtdlp=True)
			say("yt-dlp is up to date")

		manager.run(work)


def show():
	if not DownloaderDialog.instance:
		gui.mainFrame.prePopup()
		DownloaderDialog.instance = DownloaderDialog(gui.mainFrame)
		DownloaderDialog.instance.Show()
		gui.mainFrame.postPopup()
	DownloaderDialog.instance.Raise()


def retry():
	if not manager.failed:
		return ui.message("Nothing has failed")
	kind, playlist, start, end = manager.failed[0][1:]
	manager.download([f[0] for f in manager.failed], kind, playlist, start, end)


def openFolder():
	os.makedirs(folder(), exist_ok=True)
	os.startfile(folder())


def update():
	def work():
		ensureTools(updateYtdlp=True)
		say("yt-dlp is up to date")

	manager.run(work)


def menuItems():
	"""The download options shown inside chatZone, Online world."""
	return [("Search and download", show), ("Retry failed downloads", retry), ("Download progress", sayStatus),
		("Cancel download", manager.cancel), ("Open download folder", openFolder), ("Update yt-dlp", update)]


def sayStatus():
	ui.message(manager.status)
