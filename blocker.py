"""Blocks ads in YouTube's player with the filters of uBlock Origin Lite.

Qt's browser can't run that extension, so this reads the files inside it: its rules decide which addresses the player
may load, and its script takes the ads out of what YouTube sends. New releases come from the project's page on GitHub,
looked for at most once a day. All of it only touches pages of YouTube.
"""

import hashlib
import io
import json
import re
import threading
import time
import zipfile

from PySide6.QtCore import QObject, QUrl, Signal
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkRequest

NEWEST = "https://api.github.com/repos/uBlockOrigin/uBOL-home/releases/latest"
DOWNLOADS = "https://github.com/uBlockOrigin/uBOL-home/releases/download/"
LARGEST = 60_000_000
DAY = 24 * 60 * 60
SITES = ("youtube.com", "youtube-nocookie.com")
SCRIPT = "rulesets/scripting/scriptlet/main/{}.js"
KNOWN = {"urlFilter", "regexFilter", "isUrlFilterCaseSensitive", "requestDomains", "excludedRequestDomains",
         "initiatorDomains", "excludedInitiatorDomains", "resourceTypes", "excludedResourceTypes", "domainType"}


def within(host, domains):
    """Whether this is one of the domains or below one, such as www.youtube.com for youtube.com."""
    while host:
        if host in domains:
            return True
        host = host.partition(".")[2]
    return False


# ---------------------------------------------------------------- a release

def unpack(data):
    """What is needed from a release: (version, rules, script). Raises an error if it isn't put together as expected."""
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        names = set(archive.namelist())
        manifest = json.loads(archive.read("manifest.json"))
        lists = [one for one in manifest["declarative_net_request"]["rule_resources"] if one["enabled"]]
        rules, scripts = [], []
        for one in lists:
            for name in (one["path"].lstrip("/"), f"rulesets/regex/{one['id']}.json"):
                if name in names:
                    rules += [small for rule in json.loads(archive.read(name)) if (small := shorten(rule))]
            if SCRIPT.format(one["id"]) in names:
                scripts.append(archive.read(SCRIPT.format(one["id"])).decode())
        # These two find out which site it is, and tidy up afterwards.
        begin, end = (archive.read(SCRIPT.format(f"scriptlet-{name}")).decode() for name in ("begin", "end"))
    if not rules or not any(site in script for script in scripts for site in SITES):
        raise ValueError("nothing for YouTube in this release")
    return str(manifest["version"]), rules, only_on_youtube([begin, *scripts, end])


def shorten(rule):
    """The rule as [priority, blocks, condition], or nothing if it can't matter in YouTube's player."""
    kind, condition = rule["action"]["type"], rule.get("condition", {})
    if kind == "redirect" and "extensionPath" not in rule["action"].get("redirect", {}):
        return None  # only tidies up an address
    if kind not in ("block", "redirect", "allow") or not set(condition) <= KNOWN:
        return None
    if "initiatorDomains" in condition and not any(within(site, condition["initiatorDomains"]) or
                                                   within("www." + site, condition["initiatorDomains"])
                                                   for site in SITES):
        return None
    return [rule.get("priority", 1), kind != "allow", condition]


def only_on_youtube(scripts):
    hosts = "|".join(re.escape(site) for site in SITES)
    body = "\n".join(f"try {{\n{script}\n}} catch {{ }}" for script in scripts)
    return f"if (/(^|\\.)({hosts})$/.test(location.hostname)) {{\n{body}\n}}\n"


# ---------------------------------------------------------------- rules

def pattern(text):
    """An address filter as a regular expression: * is anything, ^ a separator, | an end and || the start of a host."""
    start = end = ""
    if text.startswith("||"):
        start, text = r"^[a-z][a-z0-9+.-]*://(?:[^/?#]*\.)?", text[2:]
    elif text.startswith("|"):
        start, text = "^", text[1:]
    if text.endswith("|"):
        end, text = "$", text[:-1]
    return start + "".join({"*": ".*", "^": r"(?:[^\w.%-]|$)"}.get(sign, re.escape(sign)) for sign in text) + end


class Rule:
    def __init__(self, priority, blocks, condition):
        self.rank = priority, not blocks  # with the same priority, allowing wins
        self.blocks = blocks
        self.condition = condition
        self.domains = frozenset(condition.get("requestDomains", ()))
        self.text = condition.get("urlFilter", "")
        # The longest plain piece has to be in the address, which is quick to see.
        self.piece = max(re.split(r"[*^|]", self.text), key=len).lower()
        self.expression = None

    def fits(self, address, host, initiator, kind):
        condition = self.condition
        if self.domains and not within(host, self.domains):
            return False
        if kind not in condition.get("resourceTypes", (kind,)) or kind in condition.get("excludedResourceTypes", ()):
            return False
        if within(host, condition.get("excludedRequestDomains", ())) or \
                within(initiator, condition.get("excludedInitiatorDomains", ())) or \
                "initiatorDomains" in condition and not within(initiator, condition["initiatorDomains"]):
            return False
        if "domainType" in condition:
            other = not any(within(host, (site,)) and within(initiator, (site,)) for site in SITES)
            if other != (condition["domainType"] == "thirdParty"):
                return False
        written = condition.get("regexFilter") or self.text and pattern(self.text)
        if not written:
            return True
        if self.expression is None:
            try:
                self.expression = re.compile(written, 0 if condition.get("isUrlFilterCaseSensitive") else re.I)
            except re.error:
                self.expression = re.compile(r"(?!)")  # not understood here: never fits
        return bool(self.expression.search(address))


class Rules:
    def __init__(self, rules):
        self.by_domain, self.others = {}, []
        for one in rules:
            rule = Rule(*one)
            for domain in rule.domains:
                self.by_domain.setdefault(domain, []).append(rule)
            if not rule.domains:
                self.others.append(rule)

    def block(self, address, host, initiator, kind):
        """Whether YouTube's page `initiator` may not load this."""
        found, domain = list(self.others), host
        while domain:
            found += self.by_domain.get(domain, ())
            domain = domain.partition(".")[2]
        best, small = None, address.lower()
        for rule in found:
            if rule.piece in small and (best is None or rule.rank > best.rank) and rule.fits(address, host, initiator, kind):
                best = rule
        return best is not None and best.blocks


def interceptor(blocker):
    """What the browser asks before it loads something. Made here, so that the browser is only started when needed."""
    from PySide6.QtWebEngineCore import QWebEngineUrlRequestInfo, QWebEngineUrlRequestInterceptor
    kinds = {getattr(QWebEngineUrlRequestInfo.ResourceType, "ResourceType" + ours): theirs for ours, theirs in {
        "SubFrame": "sub_frame", "Stylesheet": "stylesheet", "Script": "script", "Image": "image",
        "FontResource": "font", "Object": "object", "Media": "media", "Xhr": "xmlhttprequest", "Ping": "ping",
        "CspReport": "csp_report", "WebSocket": "websocket"}.items()}

    class Interceptor(QWebEngineUrlRequestInterceptor):
        def interceptRequest(self, info):
            initiator = info.initiator().host()
            if blocker.rules and within(initiator, SITES):
                url = info.requestUrl()
                kind = kinds.get(info.resourceType(), "other")
                if blocker.rules.block(url.toString(QUrl.ComponentFormattingOption.FullyEncoded), url.host(),
                                       initiator, kind):
                    info.block(True)

    return Interceptor()


# ---------------------------------------------------------------- in the program

class Blocker(QObject):
    changed = Signal()         # another version, or an attempt to get one ended
    _unpacked = Signal(object)

    def __init__(self, store, parent=None):
        super().__init__(parent)
        self.store = store
        self.folder = store.folder / "ublock"
        self.network = QNetworkAccessManager(self)
        self.profile = self.interceptor = self.rules = self.reply = None
        self.busy = self.failed = False
        self._unpacked.connect(self._keep)

    @property
    def on(self):
        return self.store.setting("ublock", "yes") == "yes"

    @property
    def version(self):
        return self.store.setting("ublock_version", "")

    def switch(self, on):
        self.store.save_setting("ublock", "yes" if on else "no")
        self._apply()
        self.refresh()
        self.changed.emit()

    def attach(self, profile):
        self.profile = profile
        self.interceptor = interceptor(self)  # the browser doesn't keep it alive
        profile.setUrlRequestInterceptor(self.interceptor)
        self._apply()

    def _apply(self):
        """Use what was downloaded, from the next page on."""
        if not self.profile:
            return
        from PySide6.QtWebEngineCore import QWebEngineScript
        for old in self.profile.scripts().find("ublock"):
            self.profile.scripts().remove(old)
        self.rules = None
        if not self.on:
            return
        try:
            kept = json.loads((self.folder / "filters.json").read_text("utf-8"))
            self.rules = Rules(kept["rules"])
        except (OSError, ValueError, KeyError, TypeError):
            return  # nothing downloaded yet
        script = QWebEngineScript()
        script.setName("ublock")
        script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        script.setRunsOnSubFrames(True)
        script.setSourceCode(kept["script"])
        self.profile.scripts().insert(script)

    # ---- new releases

    def refresh(self):
        """Look for a new release, unless that was done in the last day."""
        have = (self.folder / "filters.json").exists()
        asked = float(self.store.setting("ublock_checked", "0"))
        if not self.on or self.busy or have and 0 <= time.time() - asked < DAY:
            return
        self.busy = True
        self.changed.emit()
        self._get(NEWEST, self._newest)

    def _get(self, address, use):
        request = QNetworkRequest(QUrl(address))
        request.setTransferTimeout(60000)
        self.reply = reply = self.network.get(request)
        reply.downloadProgress.connect(lambda got, _all: got > LARGEST and reply.abort())

        def done():
            reply.deleteLater()
            if reply.error() != reply.NetworkError.NoError:
                self._ended(False)
            else:
                use(bytes(reply.readAll()))
        reply.finished.connect(done)

    def _newest(self, answer):
        try:
            release = json.loads(answer)
            asset = next(one for one in release["assets"] if one["name"].endswith(".chromium.zip"))
            address, (way, digest) = asset["browser_download_url"], asset["digest"].split(":")
            if way != "sha256" or not address.startswith(DOWNLOADS):
                raise ValueError(address)
        except (ValueError, KeyError, TypeError, AttributeError, StopIteration):
            return self._ended(False)
        if release["tag_name"] == self.version and (self.folder / "filters.json").exists():
            return self._ended(True)
        self._get(address, lambda data: threading.Thread(target=self._unpack, args=(data, digest), daemon=True).start())

    def _unpack(self, data, digest):
        """In a thread of its own, because it takes a second."""
        try:
            found = unpack(data) if hashlib.sha256(data).hexdigest() == digest else None
        except Exception:  # whatever is wrong with it, the version before stays
            found = None
        try:
            self._unpacked.emit(found)
        except RuntimeError:
            pass  # the program was closed meanwhile

    def _keep(self, found):
        if not found:
            return self._ended(False)
        version, rules, script = found
        try:
            self.folder.mkdir(exist_ok=True)
            new = self.folder / "filters.new"
            new.write_text(json.dumps({"version": version, "rules": rules, "script": script}), "utf-8")
            new.replace(self.folder / "filters.json")
        except OSError:
            return self._ended(False)
        self.store.save_setting("ublock_version", version)
        self._apply()
        self._ended(True)

    def _ended(self, well):
        self.busy, self.failed = False, not well
        if well:
            self.store.save_setting("ublock_checked", str(int(time.time())))
        self.changed.emit()
