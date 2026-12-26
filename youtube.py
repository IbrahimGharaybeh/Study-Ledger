"""YouTube playlists as course material: their addresses, and the page that holds YouTube's player."""

import json
import re
from urllib.parse import parse_qs, urlencode, urlsplit

SITE = "https://www.youtube.com"
HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"}
PICTURES = "https://i.ytimg.com"
# YouTube's player wants to know which site or app it is in; for an app that is its id, written like this. Nothing is
# loaded from there. With a name that can't exist, such as one ending in .invalid, videos don't play.
APP = "https://com.studyledger.app/"

# YouTube's own player on an otherwise empty page. where() tells which video is showing and how far it is, or null
# while that isn't known. Until a video really plays, its time is the one it was asked to start at.
PLAYER = """<!DOCTYPE html><meta charset="utf-8"><meta name="referrer" content="strict-origin-when-cross-origin">
<style>html, body, #player { margin: 0; width: 100%; height: 100%; border: 0; overflow: hidden; background: #000; }
p { color: #fff; font: 16px 'Segoe UI'; text-align: center; margin-top: 20vh; }</style><div id="player"></div>
<script>
let start = WANTED, playing = "", clicked = false, player;
function onYouTubeIframeAPIReady() {
    player = new YT.Player("player", {
        width: "100%", height: "100%", ...(start.video && {videoId: start.video}),
        playerVars: {listType: "playlist", list: start.list, start: start.seconds, hl: start.language,
                     rel: 0, playsinline: 1},
        events: {onStateChange: event => {
            if (event.data === 1) {
                clicked = true;
                playing = player.getVideoData().video_id;
            }
        }}});
}
function where() {
    const videos = player && player.getPlaylist && player.getPlaylist(), shown = videos && player.getVideoData();
    const number = videos ? videos.indexOf(shown && shown.video_id) : -1;
    if (number < 0) return null;
    const video = videos[number], ended = player.getPlayerState() === 0;
    const seconds = ended ? 0 : video === playing ? player.getCurrentTime() : video === start.video ? start.seconds : 0;
    return JSON.stringify({load: start.load, video, title: shown.title || "", number: number + 1, videos, seconds});
}
function go(video, seconds) {
    start = {...start, video, seconds};
    playing = "";
    const wanted = {listType: "playlist", list: start.list, index: player.getPlaylist().indexOf(video),
                    startSeconds: seconds};
    clicked ? player.loadPlaylist(wanted) : player.cuePlaylist(wanted);  // nothing may play before the first click
}
</script><script src="SITE/iframe_api" onerror="document.body.innerHTML = '<p>' + start.offline"></script>"""


def playlist_id(url):
    """The playlist an address belongs to, or nothing if it isn't one."""
    parts = urlsplit(url)
    found = parse_qs(parts.query).get("list", [""])[0]
    return found if parts.hostname in HOSTS and re.fullmatch(r"[\w-]+", found) else ""


def video_id(url):
    parts = urlsplit(url)
    found = parts.path[1:] if parts.hostname == "youtu.be" else parse_qs(parts.query).get("v", [""])[0]
    return found if re.fullmatch(r"[\w-]+", found) else ""


def seconds(url):
    found = re.fullmatch(r"(\d+)s?", parse_qs(urlsplit(url).query).get("t", [""])[0])
    return int(found[1]) if found else 0


def address(playlist, video="", at=0):
    """The playlist itself, or one of its videos at this many seconds."""
    if not video:
        return f"{SITE}/playlist?{urlencode({'list': playlist})}"
    return f"{SITE}/watch?{urlencode({'v': video, 'list': playlist} | ({'t': f'{int(at)}s'} if at >= 1 else {}))}"


def video_address(video):
    return f"{SITE}/watch?{urlencode({'v': video})}"


def about(url):
    """Where YouTube tells the title of a playlist or video. It gives an error if that is private or doesn't exist."""
    return f"{SITE}/oembed?{urlencode({'format': 'json', 'url': url})}"


def picture(video):
    return f"{PICTURES}/vi/{video}/mqdefault.jpg"


def player(playlist, video="", at=0, language="en", offline="", load=0):
    """The page with the player, waiting for a click on its play button. where() repeats `load`."""
    wanted = {"list": playlist, "video": video, "seconds": int(at), "language": language,
              "offline": offline, "load": load}
    return PLAYER.replace("WANTED", json.dumps(wanted).replace("<", "\\u003c")).replace("SITE", SITE)


def time_text(at):
    """For example 2:05 or 1:02:05."""
    minutes, rest = divmod(int(at), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{rest:02}" if hours else f"{minutes}:{rest:02}"
