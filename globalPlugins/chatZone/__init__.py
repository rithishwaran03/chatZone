# -*- coding: UTF-8 -*-
"""myChat - a private, end-to-end encrypted chat for NVDA. Developer: Rithishwaran."""
import wx
import gui
import globalPluginHandler
import scriptHandler
import addonHandler
from . import ui as chatui
from . import finder
from . import promo
from . import welcome
from . import music
from . import calls
from . import downloader
from . import updater
from . import rooms
from gui import settingsDialogs
from logHandler import log
from .settings import ChatZoneSettingsPanel

addonHandler.initTranslation()


def _safe_open():
	"""Open the chat. If anything goes wrong, show the reason instead of failing silently."""
	try:
		chatui.controller().open()
	except Exception:
		import traceback
		log.error("chatZone: could not open", exc_info=True)
		try:
			wx.MessageBox(_("chatZone could not open. Please send this text to the developer:") + "\n\n" + traceback.format_exc()[-1500:], "chatZone", wx.OK | wx.ICON_ERROR)
		except Exception:
			pass


class GlobalPlugin(globalPluginHandler.GlobalPlugin):
	scriptCategory = _("chatZone")

	def __init__(self):
		super().__init__()
		try:
			settingsDialogs.NVDASettingsDialog.categoryClasses.append(ChatZoneSettingsPanel)
		except Exception:
			log.error("chatZone: settings panel", exc_info=True)
		try:
			finder.shared()
		except Exception:
			log.error("chatZone: finder", exc_info=True)
		tray = gui.mainFrame.sysTrayIcon
		self.menuItem = tray.toolsMenu.Append(wx.ID_ANY, _("chatZone..."))
		tray.Bind(wx.EVT_MENU, lambda e: wx.CallAfter(_safe_open), self.menuItem)
		# Sign in again quietly after NVDA has finished starting, so messages keep arriving in the background.
		wx.CallLater(3000, lambda: chatui.controller().start())
		promo.start()
		welcome.start(_safe_open)
		updater.start()
		rooms.start()

	def terminate(self):
		music.stop()
		if downloader.manager.busy:
			downloader.manager.cancel()
		try:
			settingsDialogs.NVDASettingsDialog.categoryClasses.remove(ChatZoneSettingsPanel)
		except Exception:
			pass
		updater.stop()
		rooms.stop()
		promo.stop()
		welcome.stop()
		try:
			finder.shared().terminate()
		except Exception:
			pass
		try:
			gui.mainFrame.sysTrayIcon.toolsMenu.Remove(self.menuItem)
		except Exception:
			pass
		try:
			chatui.controller().stop()
		except Exception:
			pass

	@scriptHandler.script(description="Open chatZone Downloader", gesture="kb:NVDA+alt+y")
	def script_downloader(self, gesture):
		wx.CallAfter(downloader.show)

	@scriptHandler.script(description="Say chatZone download progress", gesture="kb:NVDA+alt+p")
	def script_downloadStatus(self, gesture):
		downloader.sayStatus()

	@scriptHandler.script(description=_("Answer a chatZone call"), gesture="kb:NVDA+alt+a")
	def script_answer(self, gesture):
		wx.CallAfter(calls.answer)

	@scriptHandler.script(description=_("Decline or hang up a chatZone call"), gesture="kb:NVDA+alt+d")
	def script_hangUp(self, gesture):
		wx.CallAfter(calls.hang_up)

	@scriptHandler.script(description=_("Open chatZone"), gesture="kb:NVDA+alt+c")
	def script_open(self, gesture):
		wx.CallAfter(_safe_open)

	@scriptHandler.script(description=_("Repeat the last chatZone message"), gesture="kb:NVDA+alt+l")
	def script_repeat(self, gesture):
		wx.CallAfter(chatui.controller().repeat_last)

	@scriptHandler.script(description=_("Say how many unread chatZone messages there are"), gesture="kb:NVDA+alt+u")
	def script_unread(self, gesture):
		wx.CallAfter(chatui.controller().say_unread)
