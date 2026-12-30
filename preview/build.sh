#!/usr/bin/env bash
# Build a course site as a pull-request preview, into ./preview-site.
#
# Used by a course's netlify.toml. The site links to its public address, which would lead
# readers out of the preview, so those links are pointed at the preview itself.
set -euo pipefail

course=$(pwd)
tools=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

# Hosted builds may clone without a named origin, which the course identity comes from.
if [[ -n "${REPOSITORY_URL:-}" ]]; then
    git remote set-url origin "$REPOSITORY_URL" 2>/dev/null || git remote add origin "$REPOSITORY_URL"
fi

python3 "$tools/publish.py" site build --course-repo "$course" --out "$work/site"

public_url=$(python3 -c '
import json
print(json.load(open("course-publishing.json"))["deployment"]["pages_url"].rstrip("/"))')
find "$work/site/dist" -name '*.html' -print0 |
    PUBLIC_URL="$public_url" xargs -0 perl -pi -e 's{(href|src)="\Q$ENV{PUBLIC_URL}\E/}{$1="/}g'

rm -rf "$course/preview-site"
mv "$work/site/dist" "$course/preview-site"
