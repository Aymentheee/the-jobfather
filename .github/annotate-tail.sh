#!/usr/bin/env bash
# Surface the end of a failed step's log as one GitHub error annotation, so the
# cause is readable from the run summary (and the public API) without the raw logs.
set -u
log="$1"
title="$2"
[ -f "$log" ] || exit 0
body=$(tail -n 40 "$log" | sed -e 's/%/%25/g' -e 's/\r//g' | sed ':a;N;$!ba;s/\n/%0A/g')
echo "::error title=${title} failed::${body}"
