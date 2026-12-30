"""Builds one language's voice pack from its Kaggle recordings and leaves it in a DRAFT release.

Usage: python make_pack.py fr 1     (needs KAGGLE_API_TOKEN, KAGGLE_USER and GH_TOKEN in the environment)
letters/<lang>.json lists every clip the pack must have, with the length of its text.
"""
import concurrent.futures as cf
import json
import os
import re
import statistics
import subprocess
import sys
import time
import zipfile

import requests
from kaggle.api.kaggle_api_extended import KaggleApi
from kagglesdk.kernels.types.kernels_api_service import ApiListKernelSessionOutputRequest

PART_BYTES = 6 * 1024 * 1024
lang, version = sys.argv[1], int(sys.argv[2])
tag = f"voice-{lang}-v{version}"
letters = json.load(open(f"letters/{lang}.json"))
user = os.environ["KAGGLE_USER"]
api = KaggleApi()
api.authenticate()


def outputs(kernel):
    files, token = {}, None
    with api.build_kaggle_client() as client:
        while True:
            ask = ApiListKernelSessionOutputRequest()
            ask.user_name, ask.kernel_slug = user, kernel
            if token:
                ask.page_token = token
            r = client.kernels.kernels_api_client.list_kernel_session_output(ask)
            files.update({f.file_name: f.url for f in r.files or []})
            token = r.next_page_token
            if not token:
                return files


def fetch(kernel):
    """Unpacks a recording's clips over the ones already here."""
    files = outputs(kernel)
    zips = sorted(f for f in files if f.endswith(".zip"))
    for name in zips:
        for attempt in range(5):
            try:
                r = requests.get(files[name], timeout=(20, 300))
                r.raise_for_status()
                open("part.zip", "wb").write(r.content)
                with zipfile.ZipFile("part.zip") as z:
                    assert z.testzip() is None
                    for item in z.namelist():
                        if re.fullmatch(r"\w+\.mp3", item):
                            open("mp3/" + item, "wb").write(z.read(item))
                break
            except Exception as e:
                print(name, type(e).__name__, "again", flush=True)
                time.sleep(10)
        else:
            sys.exit("could not fetch " + name)
    print(len(zips), "files", flush=True)


def measure(key):
    path = f"mp3/{key}.mp3"
    e = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", path, "-af", "ebur128=peak=true,silencedetect=n=-45dB:d=1.3",
                        "-f", "null", "-"], capture_output=True, text=True, errors="replace").stderr
    h = re.search(r"Duration: (\d+):(\d+):([\d.]+)", e)
    seconds = int(h[1]) * 3600 + int(h[2]) * 60 + float(h[3])
    silence = max([float(x) for x in re.findall(r"silence_duration: ([\d.]+)", e)], default=0)
    loud = float(re.findall(r"I:\s+(-?[\d.]+) LUFS", e)[-1])
    ogg = f"ogg/{key}.ogg"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", path, "-ac", "1", "-ar", "24000", "-c:a", "libvorbis", "-q:a", "3", ogg], check=True)
    return seconds, silence, loud


os.makedirs("mp3"), os.makedirs("ogg"), os.makedirs("out")
fetch("atlas-voice-" + lang)
if lang in ("en", "fr", "es", "pt"):  # their first recording stopped part-way; the second one has the rest
    fetch(f"atlas-voice-{lang}-more")
missing = [k for k in letters if not os.path.exists(f"mp3/{k}.mp3")]
if missing:
    sys.exit(f"{lang}: {len(missing)} of {len(letters)} clips are missing: {missing[:10]}")

with cf.ThreadPoolExecutor(os.cpu_count()) as pool:
    found = dict(zip(letters, pool.map(measure, letters)))
rate = {k: letters[k] / found[k][0] for k in letters}
middle = statistics.median(rate.values())
lines = [f"{lang}: {len(found)} clips, {sum(f[0] for f in found.values()) / 3600:.1f} hours, letters per second {middle:.1f}, "
         f"loudness {min(f[2] for f in found.values())} to {max(f[2] for f in found.values())}"]
for k, (seconds, silence, loud) in found.items():
    odd = []
    if not 0.78 < rate[k] / middle < 1.28:
        odd.append(f"rate {rate[k]:.1f}")
    if silence > 1.6:
        odd.append(f"silence {silence}")
    if not -24 < loud < -19.5:
        odd.append(f"loudness {loud}")
    if odd:
        lines.append(f"  {k} {seconds:.1f}s {', '.join(odd)}")

parts, current, size = [], [], 0
for k in letters:
    s = os.path.getsize(f"ogg/{k}.ogg")
    if current and size + s > PART_BYTES:
        parts.append(current)
        current, size = [], 0
    current.append(k)
    size += s
parts.append(current)
total = 0
for i, part in enumerate(parts, 1):
    path = f"out/voicepack_{lang}_{i}.zip"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_STORED) as z:
        for k in part:
            z.write(f"ogg/{k}.ogg", k + ".ogg")
        if i == len(parts):  # last, so a pack only counts as installed once every part arrived
            z.writestr("manifest.json", json.dumps({"version": version, "lang": lang, "files": {k: k + ".ogg" for k in letters}}, indent=1))
    total += os.path.getsize(path)
with zipfile.ZipFile("out/samples.zip", "w", zipfile.ZIP_STORED) as z:
    for k in list(letters)[5:: max(1, len(letters) // 12)]:
        z.write(f"mp3/{k}.mp3", k + ".mp3")
lines.insert(1, f"PACK {lang} version {version} parts {len(parts)} mb {total / 1024 / 1024:.0f}")
report = "\n".join(lines)
print(report, flush=True)
open("out/check.txt", "w").write(report)

old = subprocess.run(["gh", "release", "view", tag, "--json", "isDraft", "--jq", ".isDraft"], capture_output=True, text=True)
if old.stdout.strip() == "false":
    sys.exit(tag + " is already published; not touching it")
if old.stdout.strip() == "true":
    subprocess.run(["gh", "release", "delete", tag, "--yes"], check=True)
subprocess.run(["gh", "release", "create", tag, "--draft", "--latest=false", "--title", f"Voice pack {lang} v{version}", "--notes", lines[1]], check=True)
files = sorted("out/" + f for f in os.listdir("out"))
for i in range(0, len(files), 10):
    for attempt in range(4):
        if subprocess.run(["gh", "release", "upload", tag, "--clobber", *files[i:i + 10]]).returncode == 0:
            break
        time.sleep(15)
    else:
        sys.exit("upload failed")
print("DRAFT READY", tag, len(files), "files")
