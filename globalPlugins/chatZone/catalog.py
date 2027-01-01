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


RADIO_TAGS = ["All", "news", "music", "film songs", "devotional", "classical", "pop", "rock", "jazz", "talk", "sports"]


def radio(language="Tamil", tag="All", search=""):
	"""[(station name, stream address)] from the free radio-browser.info directory."""
	q = {"hidebroken": "true", "order": "clickcount", "reverse": "true", "limit": 200}
	if not language.startswith("All"):
		q["language"] = language.lower()
	if tag != "All":
		q["tag"] = tag
	if search.strip():
		q["name"] = search.strip()
	error = None
	for server in ("de1", "de2", "nl1", "at1"):
		try:
			data = json.loads(_get("https://%s.api.radio-browser.info/json/stations/search?%s" % (server, urllib.parse.urlencode(q))).decode("utf-8"))
			return [(s["name"].strip(), s["url_resolved"]) for s in data if s.get("url_resolved")]
		except Exception as e:
			error = e
	raise error


def library(path):
	"""Favourites and recently played: {"fav": [[kind, name, url]], "recent": [...]}"""
	try:
		with open(path, encoding="utf-8") as f:
			data = json.load(f)
	except (OSError, ValueError):
		data = {}
	return {"fav": data.get("fav", []), "recent": data.get("recent", []), "list": data.get("list", [])}


def remember(path, key, item):
	"""Add to "recent" (newest first) or switch a favourite on or off. Returns True when added."""
	data = library(path)
	item = list(item)
	added = key == "recent" or item not in data[key]
	data[key] = [x for x in data[key] if x != item]
	if added:
		data[key].insert(len(data[key]) if key == "list" else 0, item)  # a playlist keeps the order songs were added
	del data[key][200:]
	with open(path, "w", encoding="utf-8") as f:
		json.dump(data, f)
	return added


# category: (English word, Tamil word) used to search the free podcast directory for audio stories
STORY_CATS = {"All": ("", ""), "Love": ("love", "காதல்"), "Thriller": ("thriller", "திரில்லர்"), "Horror": ("horror", "பேய்"),
	"Crime": ("crime", "குற்ற"), "History": ("historical", "வரலாற்று"), "Devotional": ("devotional", "ஆன்மீக"),
	"Kids": ("kids", "சிறுவர்"), "Moral": ("moral", "நீதி"), "Novels": ("audiobook", "நாவல்")}


def stories(language="Tamil", category="All", search=""):
	english, tamil = STORY_CATS.get(category, ("", ""))
	name = "" if language.startswith("All") else language
	terms = [" ".join(w for w in (search.strip(), english, name, "story") if w)]
	if name == "Tamil":
		terms.append(" ".join(w for w in (search.strip(), tamil, "கதை") if w))
	found = {}
	for term in terms:
		q = {"media": "podcast", "term": term, "limit": 50, "country": "IN", "explicit": "No"}
		data = json.loads(_get("https://itunes.apple.com/search?" + urllib.parse.urlencode(q)).decode("utf-8"))
		for r in data.get("results", []):
			if r.get("feedUrl"):
				found.setdefault(r["feedUrl"], r["collectionName"])
	return [(title, feed) for feed, title in found.items()]


def chapters(feed):
	"""Story parts, first part first (feeds usually list the newest first)."""
	return episodes(feed)[::-1]


MUSIC_CATS = ["All", "devotional", "folk", "classical", "instrumental", "children"]


def music(language="Tamil", category="All", search=""):
	"""[(album title, identifier)]: audio on the Internet Archive that carries a free licence."""
	query = "mediatype:audio AND licenseurl:(*creativecommons* OR *publicdomain*)"
	if not language.startswith("All"):
		query += " AND language:(%s OR %s)" % (language, dict(LANGS)[language])
	if category != "All":
		query += " AND (subject:(%s) OR title:(%s))" % (category, category)
	words = re.sub(r"[^\w\u0B80-\u0BFF\s]", " ", search).strip()
	if words:
		query += " AND (%s)" % words
	q = {"q": query, "fl[]": ["identifier", "title"], "rows": 60, "sort[]": "downloads desc", "output": "json"}
	data = json.loads(_get("https://archive.org/advancedsearch.php?" + urllib.parse.urlencode(q, doseq=True)).decode("utf-8"))
	return [(str(d.get("title") or d["identifier"]), d["identifier"]) for d in data["response"]["docs"]]


def songs(identifier):
	"""[(song title, mp3 address)] of one album."""
	data = json.loads(_get("https://archive.org/metadata/" + urllib.parse.quote(identifier)).decode("utf-8"))
	base = "https://archive.org/download/%s/" % urllib.parse.quote(identifier)
	return [(str(f.get("title") or f["name"].rsplit("/", 1)[-1][:-4]), base + urllib.parse.quote(f["name"]))
		for f in data.get("files", []) if f["name"].lower().endswith(".mp3")]
