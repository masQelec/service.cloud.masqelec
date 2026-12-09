"""Generate R23's URL-free evidence from the reviewed Cloud Git revisions."""

from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import urlsplit

from lib import pvr_channel_metadata as repair, pvr_playlist_convergence as convergence
from lib import pvr_playlist_metadata

def stream_key(url):
    parsed = urlsplit(url)
    path = re.fullmatch(r"/live/[^/]+/[^/]+/([0-9]+)\.(?:ts|m3u8)", parsed.path)
    if not path or parsed.query or parsed.fragment or parsed.username is not None:
        return None
    return parsed.scheme, parsed.netloc, path[1]


def history_key(cuid, name, url):
    identity = json.dumps([cuid, name, *stream_key(url)], ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(identity.encode("ascii")).hexdigest()


LEGACY = "da100abdafcdb1659f99ac7a9b25336bf6e86e47"
TARGET = "4ca3bccdfc16f935ed483b8b3149f0723bcc8955"


def git_blob(repo, revision, filename):
    return subprocess.check_output(
        ["git", "-C", str(repo), "show", f"{revision}:pvr/{filename}"]
    )


def generate(repo):
    raw = git_blob(repo, LEGACY, "playlist.m3u")
    # The legacy format predates the requirement for two agreeing LCN fields.
    lines = raw.decode("utf-8-sig").splitlines()
    legacy = [
        (stream_key(url), info.partition(",")[2].strip(),
         dict(pvr_playlist_metadata._ATTR.findall(info.partition(",")[0])).get("tvg-id"))
        for info, url in zip(lines, lines[1:])
        if info.startswith("#EXTINF:") and url.startswith(("http://", "https://"))
    ]
    legacy_counts = Counter(key for key, _, _ in legacy)
    previous = {key: (name, epg) for key, name, epg in legacy if key and legacy_counts[key] == 1}

    target = git_blob(repo, TARGET, "playlist_HLS.m3u")
    transition = json.loads(repair.TRANSITION_POLICY.read_text(
        encoding="utf-8"
    ))
    template = hashlib.sha256(target).hexdigest()
    if template != transition["hls_template_sha256"]:
        raise ValueError("unexpected target template digest")
    rejected = set(transition.get("reject_matches", {})) | set(transition["add"])
    urls = convergence._urls(target)
    entries = pvr_playlist_metadata.parse_metadata(target)
    if len(urls) != len(entries) or any(count != 1 for count in urls.values()):
        raise ValueError("ambiguous target playlist")
    target_counts = Counter(map(stream_key, urls))
    names = {}
    for entry, url in zip(entries, urls):
        key = stream_key(url)
        name, epg = previous.get(key, ("", ""))
        if (entry.cuid not in rejected and name and name != entry.name and target_counts[key] == 1
                and (not epg or not entry.epg_id or epg == entry.epg_id)):
            names[history_key(entry.cuid, entry.name, url)] = name
    return dict(template_sha256=template,
                legacy_revision=LEGACY, target_revision=TARGET, names=names)


if __name__ == "__main__":
    print(json.dumps(generate(Path(sys.argv[1])), ensure_ascii=False, indent=2, sort_keys=True))
