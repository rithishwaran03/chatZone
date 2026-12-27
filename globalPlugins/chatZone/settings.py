# -*- coding: UTF-8 -*-
"""The chatZone category in NVDA settings."""
import threading
import wx
import addonHandler
from gui import guiHelper, settingsDialogs
from logHandler import log
from . import sounds, providers

addonHandler.initTranslation()


class FriendsMirrorSettingsPanel(settingsDialogs.SettingsPanel):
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
		sounds.set_ring(sounds.RINGS[self.ringChoice.GetSelection()][1])
		sounds.set_enabled(self.soundCheck.GetValue())
		sounds.set_tone(sounds.TONES[self.toneChoice.GetSelection()][1])
		providers.save_gemini(self.getKey(), self.modelBox.GetValue().strip(), self.fetched)
