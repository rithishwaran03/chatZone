# -*- coding: UTF-8 -*-
"""Live TV (public iptv-org lists) and podcasts (Apple's podcast directory)."""
import json
import os
import re
import shutil
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

TV = "https://iptv-org.github.io/iptv/"
LANGS = [("Tamil", "tam"), ("English", "eng"), ("Hindi", "hin"), ("Telugu", "tel"), ("Malayalam", "mal"),
	("Kannada", "kan"), ("Bengali", "ben"), ("Arabic", "ara"), ("French", "fra"), ("Spanish", "spa"), ("All languages", "")]
TV_CATS = ["All", "News", "Entertainment", "Movies", "Music", "Kids", "Sports", "Documentary", "Education", "Religious", "Comedy", "General"]
PODCAST_CATS = {"All": 0, "News": 1489, "Comedy": 1303, "Education": 1304, "Technology": 1318, "Business": 1321, "Music": 1310,
	"Kids": 1305, "Sports": 1545, "Health": 1512, "History": 1487, "Religion": 1314, "TV and film": 1309, "Society": 1324}


def _get(url, limit=40 * 1024 * 1024):
	req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 chatZone"})
	with urllib.request.urlopen(req, timeout=30) as r:
		return r.read(limit)


def channels(lang="tam", category="All", search=""):
	"""[(name, stream address)]"""
	url = TV + ("languages/%s.m3u" % lang if lang else "index.category.m3u")
	out, info = [], None
	for line in _get(url).decode("utf-8", "replace").splitlines():
		if line.startswith("#EXTINF"):
			group = re.search(r'group-title="([^"]*)"', line)
			info = (line.rsplit(",", 1)[-1].strip(), group.group(1) if group else "")
		elif info and line.startswith("http"):
			name, group = info
			if "XXX" not in group and (category == "All" or category in group.split(";")) and search.lower() in name.lower():
				out.append((name, line.strip()))
			info = None
	return out


def podcasts(language="Tamil", category="All", search=""):
	"""[(title, feed address)]. The directory has no language filter, so the language name is searched."""
	words = [search.strip(), "" if language.startswith("All") else language]
	q = {"media": "podcast", "term": " ".join(w for w in words if w) or "podcast", "limit": 50, "country": "IN", "explicit": "No"}
	if PODCAST_CATS.get(category):
		q["genreId"] = PODCAST_CATS[category]
	data = json.loads(_get("https://itunes.apple.com/search?" + urllib.parse.urlencode(q)).decode("utf-8"))
	return [(r["collectionName"], r["feedUrl"]) for r in data.get("results", []) if r.get("feedUrl")]


def episodes(feed):
	"""[(title, audio or video address)], newest first as the feed lists them."""
	out = []
	for item in ET.fromstring(_get(feed)).iter("item"):
		media = item.find("enclosure")
		if media is not None and str(media.get("url", "")).startswith("http"):
			title = item.findtext("title") or "Episode"
			if str(media.get("type", "")).startswith("video"):
				title += " (video)"
			out.append((title, media.get("url")))
	return out


def clean(name):
	"""A name that is safe for a file or folder."""
	return re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", name).strip(" .")[:80] or "podcast"


def file_name(title, url):
	ext = re.search(r"\.(mp3|m4a|mp4|aac|ogg|opus|wav|m4v|mov)(?=$|\?)", url, re.I)
	return clean(title) + (ext.group(0).lower() if ext else ".mp3")


def save(url, path):
	"""Download one file; a file that is already there is kept."""
	if os.path.exists(path):
		return
	os.makedirs(os.path.dirname(path), exist_ok=True)
	req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 chatZone"})
	with urllib.request.urlopen(req, timeout=60) as r, open(path + ".part", "wb") as f:
		shutil.copyfileobj(r, f)
	os.replace(path + ".part", path)
