# -*- coding: UTF-8 -*-
"""The chatZone category in NVDA settings."""
import threading
import wx
import addonHandler
from gui import guiHelper, settingsDialogs
from logHandler import log
from . import sounds, providers, downloader, updater

addonHandler.initTranslation()


class ChatZoneSettingsPanel(settingsDialogs.SettingsPanel):
	title = _("chatZone")

	def makeSettings(self, settingsSizer):
		h = guiHelper.BoxSizerHelper(self, sizer=settingsSizer)
		self.toneChoice = h.addLabeledControl(_("&Notification sound:"), wx.Choice, choices=[x[0] for x in sounds.TONES])
		names = [x[1] for x in sounds.TONES]
		self.toneChoice.SetSelection(names.index(sounds.get_tone()) if sounds.get_tone() in names else 0)
		self.toneChoice.Bind(wx.EVT_CHOICE, lambda e: sounds.preview_tone(sounds.TONES[self.toneChoice.GetSelection()][1]))
		self.toneBtn = wx.Button(self, label=_("&Play the notification sound"))
		h.addItem(self.toneBtn)
		self.toneBtn.Bind(wx.EVT_BUTTON, lambda e: sounds.preview_tone(sounds.TONES[self.toneChoice.GetSelection()][1]))
		self.ringChoice = h.addLabeledControl(_("Choose call &ringtone:"), wx.Choice, choices=[x[0] for x in sounds.RINGS])
		self.ringChoice.SetSelection([x[1] for x in sounds.RINGS].index(sounds.get_ring()))
		self.ringChoice.Bind(wx.EVT_CHOICE, lambda e: sounds.play_ring(sounds.RINGS[self.ringChoice.GetSelection()][1]))
		self.soundCheck = wx.CheckBox(self, label=_("Play &sound effects"))
		h.addItem(self.soundCheck)
		self.soundCheck.SetValue(sounds.is_enabled())
		self.makeGemini(h)
		self.makeDownloader(h)
		row = wx.BoxSizer(wx.HORIZONTAL)
		update = wx.Button(self, label="Check for chatZone &updates")
		self.autoUpdate = wx.CheckBox(self, label="Automatically check for updates when NVDA starts")
		self.autoUpdate.SetValue(updater.auto_enabled())
		row.Add(update, 0, wx.RIGHT, 8)
		row.Add(self.autoUpdate, 0, wx.ALIGN_CENTER_VERTICAL)
		h.addItem(row)
		update.Bind(wx.EVT_BUTTON, lambda e: updater.check(update))

	def makeDownloader(self, h):
		c, d = downloader.conf(), downloader

		def choice(label, pairs, value):
			box = h.addLabeledControl(label, wx.Choice, choices=[p[1] for p in pairs])
			keys = [p[0] for p in pairs]
			box.SetSelection(keys.index(value) if value in keys else 0)
			box.keys = keys
			return box

		def check(label, key):
			box = wx.CheckBox(self, label=label)
			box.SetValue(c[key])
			h.addItem(box)
			return box

		self.dl = {
			"vq": choice("Download video quality:", d.VQ, c["vq"]),
			"vf": choice("Download video format:", [(x, x.upper()) for x in d.VF], c["vf"]),
			"af": choice("Download audio format:", [(x, x.upper()) for x in d.AF], c["af"]),
			"aq": choice("Download audio quality:", [(x, x + " kbps") for x in d.AQ], c["aq"]),
			"all": choice("When downloading:", d.ALL, c["all"]),
		}
		self.dl["af"].Bind(wx.EVT_CHOICE, lambda e: self.updateQuality())
		self.updateQuality()
		self.dlFolder = h.addLabeledControl("Download folder (empty for Downloads):", wx.TextCtrl, value=c["folder"])
		browse = wx.Button(self, label="Choose download folder...")
		h.addItem(browse)
		browse.Bind(wx.EVT_BUTTON, self.onBrowse)
		self.dlChecks = {key: check(label, key) for key, label in (
			("subfolder", "Separate folder for each playlist"),
			("number", "Add the playlist number to file names"),
			("skip", "Skip videos downloaded before"),
			("meta", "Add title, artist and thumbnail to files"),
			("subs", "Download subtitles with video"),
			("progress", "Beep for download progress"),
		)}
		self.dlLang = h.addLabeledControl("Subtitle languages:", wx.TextCtrl, value=c["sublang"])
		self.dlLimit = h.addLabeledControl("Speed limit in KB per second (0 is no limit):", wx.SpinCtrl, min=0, max=1000000)
		self.dlLimit.SetValue(c["limit"])

	def updateQuality(self):
		box = self.dl["af"]
		self.dl["aq"].Enable(box.keys[box.GetSelection()] not in downloader.LOSSLESS)

	def onBrowse(self, evt):
		d = wx.DirDialog(self, "Download folder", self.dlFolder.GetValue() or downloader.folder())
		if d.ShowModal() == wx.ID_OK:
			self.dlFolder.SetValue(d.GetPath())
		d.Destroy()

	def saveDownloader(self):
		c = downloader.conf()
		for key, box in self.dl.items():
			c[key] = box.keys[box.GetSelection()]
		for key, box in self.dlChecks.items():
			c[key] = box.GetValue()
		c["folder"] = self.dlFolder.GetValue().strip()
		c["sublang"] = self.dlLang.GetValue().strip()
		c["limit"] = self.dlLimit.GetValue()

	def makeGemini(self, h):
		cfg = providers.gemini_config()
		# Two boxes on top of each other: stars, or the key as typed.
		h.addItem(wx.StaticText(self, label=_("Gemini API &key:")))
		line = wx.BoxSizer(wx.HORIZONTAL)
		self.keyHidden = wx.TextCtrl(self, value=cfg["key"], style=wx.TE_PASSWORD, size=(300, -1))
		# NVDA names a box from the text created just before it, so the second box has its own.
		hiddenLabel = wx.StaticText(self, label=_("Gemini API &key:"))
		hiddenLabel.Hide()
		self.keyShown = wx.TextCtrl(self, value=cfg["key"], size=(300, -1))
		self.keyShown.Hide()
		self.showKey = wx.CheckBox(self, label=_("Sho&w API key"))
		line.Add(self.keyHidden, 1)
		line.Add(self.keyShown, 1)
		line.Add(self.showKey, 0, wx.ALIGN_CENTER_VERTICAL | wx.LEFT, 8)
		h.addItem(line)
		self.showKey.Bind(wx.EVT_CHECKBOX, self.onShowKey)
		self.modelBox = h.addLabeledControl(_("AI &model:"), wx.ComboBox, choices=cfg["models"], style=wx.CB_DROPDOWN)
		self.modelBox.SetValue(cfg["model"])
		self.refreshBtn = wx.Button(self, label=_("&Refresh model list"))
		h.addItem(self.refreshBtn)
		self.testBtn = wx.Button(self, label=_("&Test AI connection"))
		h.addItem(self.testBtn)
		h.addItem(wx.StaticText(self, label=_("With no key, chatZone uses its built-in free AI.")))
		self.refreshBtn.Bind(wx.EVT_BUTTON, self.onRefresh)
		self.testBtn.Bind(wx.EVT_BUTTON, self.onTest)
		self.fetched = None

	def onShowKey(self, evt):
		show = self.showKey.GetValue()
		old, new = (self.keyHidden, self.keyShown) if show else (self.keyShown, self.keyHidden)
		new.SetValue(old.GetValue())
		old.Hide()
		new.Show()
		self.Layout()

	def getKey(self):
		return (self.keyShown if self.showKey.GetValue() else self.keyHidden).GetValue().strip()

	def background(self, work, done):
		"""Runs work off the main thread. done(result, error) is skipped if the dialog has closed."""
		self.refreshBtn.Disable()
		self.testBtn.Disable()

		def finish(result, error):
			if not self:
				return
			self.refreshBtn.Enable()
			self.testBtn.Enable()
			done(result, error)

		def run():
			try:
				result, error = work(), None
			except RuntimeError as e:
				result, error = None, str(e)
			except Exception as e:
				log.error("chatZone: Gemini request failed", exc_info=True)
				result, error = None, str(e)
			wx.CallAfter(finish, result, error)

		threading.Thread(target=run, daemon=True).start()

	def message(self, text, ok=True):
		sounds.play("success" if ok else "error")
		wx.MessageBox(text, _("chatZone"), wx.OK | (wx.ICON_INFORMATION if ok else wx.ICON_ERROR), self)

	def onRefresh(self, evt):
		key = self.getKey()
		if not key:
			return self.message(_("Type your Gemini API key first."), False)

		def done(models, error):
			if error:
				return self.message(error, False)
			current = self.modelBox.GetValue()
			self.fetched = models
			self.modelBox.Set(models)
			self.modelBox.SetValue(current or models[0])
			self.message(_("%d models downloaded.") % len(models))

		self.background(lambda: providers.gemini_models(key), done)

	def onTest(self, evt):
		key, model = self.getKey(), self.modelBox.GetValue().strip()
		if not key or not model:
			return self.message(_("Type your Gemini API key and choose a model first."), False)

		def done(reply, error):
			if error:
				self.message(_("The connection failed.\n%s") % error, False)
			else:
				self.message(_("The connection works. %s replied: %s") % (model, reply[:100]))

		self.background(lambda: providers.gemini_chat(key, model, [{"role": "user", "content": "Reply with the word OK."}]), done)

	def onSave(self):
		self.saveDownloader()
		updater.set_auto(self.autoUpdate.GetValue())
		sounds.set_ring(sounds.RINGS[self.ringChoice.GetSelection()][1])
		sounds.set_enabled(self.soundCheck.GetValue())
		sounds.set_tone(sounds.TONES[self.toneChoice.GetSelection()][1])
		providers.save_gemini(self.getKey(), self.modelBox.GetValue().strip(), self.fetched)
