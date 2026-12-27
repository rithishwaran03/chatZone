# -*- coding: UTF-8 -*-
"""Records a call: everyone's sound is mixed into one WAV file."""
import array
import os
import threading
import time
import wave


class Recorder(object):
	def __init__(self, rate):
		self.rate = rate
		self.start = time.time()
		self.mix = array.array("i")
		self.ends = {}
		self.lock = threading.Lock()

	def add(self, source, pcm):
		samples = array.array("h", pcm)
		with self.lock:
			now = int((time.time() - self.start) * self.rate) - len(samples)
			at = max(0, now, self.ends.get(source, 0))
			end = self.ends[source] = at + len(samples)
			if end > len(self.mix):
				self.mix.extend([0] * (end - len(self.mix)))
			for i, v in enumerate(samples):
				self.mix[at + i] += v

	def save(self):
		"""Returns the file path, or None if there was no sound."""
		with self.lock:
			if not self.mix:
				return None
			folder = os.path.join(os.path.expanduser("~"), "Documents", "chatZone recordings")
			os.makedirs(folder, exist_ok=True)
			path = os.path.join(folder, time.strftime("call %Y-%m-%d %H-%M-%S.wav"))
			data = array.array("h", (max(-32768, min(32767, v)) for v in self.mix))
			with wave.open(path, "wb") as w:
				w.setnchannels(1)
				w.setsampwidth(2)
				w.setframerate(self.rate)
				w.writeframes(data.tobytes())
			return path
