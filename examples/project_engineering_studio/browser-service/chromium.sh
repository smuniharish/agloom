#!/bin/sh
set -eu
: "${EVIDENCE_BROWSER_PROXY:?Evidence browser proxy must be running}"
# Chrome for Testing ignores --force-webrtc-ip-handling-policy and reads the
# profile preference instead, so seed it into the fresh profile Playwright
# creates. Refuse to start without one rather than allow WebRTC UDP around the
# evidence proxy.
seeded=false
for argument in "$@"; do
  case "$argument" in
    --user-data-dir=*)
      profile="${argument#--user-data-dir=}"
      mkdir -p "$profile/Default"
      printf '%s' '{"webrtc":{"ip_handling_policy":"disable_non_proxied_udp"}}' \
        > "$profile/Default/Preferences"
      seeded=true
      ;;
  esac
done
if [ "$seeded" != true ]; then
  echo "agloom-chromium: --user-data-dir=<profile> is required" >&2
  exit 64
fi
exec /usr/local/bin/agloom-chromium-real "$@" \
  --proxy-server="$EVIDENCE_BROWSER_PROXY" \
  --proxy-bypass-list="<-loopback>" \
  --disable-quic \
  --force-webrtc-ip-handling-policy=disable_non_proxied_udp