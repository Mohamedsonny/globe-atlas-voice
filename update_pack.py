"""Makes a voice pack's next version from the published one and zips of its re-recorded clips.

Usage: python update_pack.py ar 3 4 111     (needs GH_TOKEN; the new version's DRAFT release holds changed_<lang>_<n>.zip files)
"""
import glob
import json
import os
import re
import subprocess
import sys
import zipfile

PART_BYTES = 6 * 1024 * 1024
lang, old, new, expected = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4])
tag = f"voice-{lang}-v{new}"


def gh(*args):
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True).stdout


if gh("release", "view", tag, "--json", "isDraft", "--jq", ".isDraft").strip() != "true":
    sys.exit(tag + " is not a draft; not touching it")
gh("release", "download", f"voice-{lang}-v{old}", "-p", f"voicepack_{lang}_*.zip", "-D", "old")
gh("release", "download", tag, "-p", f"changed_{lang}_*.zip", "-D", "new")
order, clips, files = [], {}, {}
for path in sorted(glob.glob("old/*.zip"), key=lambda p: int(re.search(r"_(\d+)\.zip$", p)[1])):
    with zipfile.ZipFile(path) as z:
        for name in z.namelist():
            if name == "manifest.json":
                files = json.loads(z.read(name))["files"]
            else:
                order.append(name)
                clips[name] = z.read(name)
assert len(order) == len(set(order)) and set(files.values()) == set(order), "the old pack is not whole"
changed = []
for path in glob.glob("new/*.zip"):
    with zipfile.ZipFile(path) as z:
        assert z.testzip() is None
        for name in z.namelist():
            assert name in clips, "a new clip the old pack does not have"
            clips[name] = z.read(name)
            changed.append(name)
assert len(set(changed)) == expected, f"{len(set(changed))} changed clips instead of {expected}"

parts, current, size = [], [], 0
for name in order:
    if current and size + len(clips[name]) > PART_BYTES:
        parts.append(current)
        current, size = [], 0
    current.append(name)
    size += len(clips[name])
parts.append(current)
os.makedirs("out")
for i, part in enumerate(parts, 1):
    with zipfile.ZipFile(f"out/voicepack_{lang}_{i}.zip", "w", zipfile.ZIP_STORED) as z:
        for name in part:
            z.writestr(name, clips[name])
        if i == len(parts):  # last, so a pack only counts as installed once every part arrived
            z.writestr("manifest.json", json.dumps({"version": new, "lang": lang, "files": files}, indent=1))
total = sum(os.path.getsize(p) for p in glob.glob("out/*.zip"))
report = f"PACK {lang} version {new} parts {len(parts)} mb {total / 1024 / 1024:.0f} clips {len(order)} changed {len(changed)}"
open("out/check.txt", "w").write(report)
gh("release", "upload", tag, "--clobber", *sorted(glob.glob("out/*")))
for path in glob.glob("new/*.zip"):
    gh("release", "delete-asset", tag, os.path.basename(path), "--yes")
print("DRAFT READY", report)
