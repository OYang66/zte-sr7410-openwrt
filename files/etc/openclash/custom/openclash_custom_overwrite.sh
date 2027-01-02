#!/bin/sh
. /usr/share/openclash/ruby.sh
. /usr/share/openclash/log.sh
. /lib/functions.sh

# This script is called by /etc/init.d/openclash
# Add your custom overwrite scripts here, they will take effect after the OpenClash own scripts

LOG_TIP "Start Running Custom Overwrite Scripts..."
CONFIG_FILE="$1"

# Prepend domestic speedtest DIRECT bypass & Google Play CDN / AI service routing
# so speedtests never use Fake-IP or proxy detours and GFW-poisoned CDN replies never hit DIRECT.
if [ -n "$CONFIG_FILE" ] && [ -f "$CONFIG_FILE" ] && [ "$(uci -q get openclash.sr7410_optimize.enable)" = "1" ]; then
	if command -v ruby >/dev/null 2>&1; then
		match_target="$(ruby_read "$CONFIG_FILE" "['rules'].find { |r| r.to_s.start_with?('MATCH,') }.to_s.sub(/^MATCH,/, '')")"
	else
		match_target=""
	fi
	if [ -z "$match_target" ]; then
		match_target="$(awk '
			/^rules:/ { in_rules=1; next }
			in_rules && /^[a-zA-Z0-9_-]+:/ { exit }
			in_rules && /^[[:space:]]*-[[:space:]]*["'\'']?MATCH,/ {
				line=$0
				sub(/^[[:space:]]*-[[:space:]]*["'\'']?MATCH,/, "", line)
				sub(/["'\''][[:space:]]*(#.*)?$/, "", line)
				sub(/[[:space:]]*(#.*)?$/, "", line)
				target=line
			}
			END { if (target != "") print target }
		' "$CONFIG_FILE")"
	fi

	PREP_RULES="/tmp/sr7410_oc_prepend_rules.yaml"
	{
		echo "rules:"
		for d in \
			cnspeedtest.com cnspeedtest.cn duoweisoft.com \
			chinataier.cn chinataier.com caict.ac.cn taier.cn taierapp.com speedtest.cn \
			pool.ntp.org right.com.cn dismall.com geetest.com aliapp.org mmstat.com \
			chiphell.com ngabbs.com \
			apps.apple.com itunes.apple.com mzstatic.com aaplimg.com \
			cdn-apple.com phobos.apple.com blobstore.apple.com
		do
			printf "  - 'DOMAIN-SUFFIX,%s,DIRECT'\n" "$d"
		done
		for d in \
			ntp.ubuntu.com swcdn.apple.com swscan.apple.com mesu.apple.com
		do
			printf "  - 'DOMAIN,%s,DIRECT'\n" "$d"
		done
		case "$match_target" in
			""|DIRECT|REJECT|REJECT-DROP|PASS) ;;
			*)
				match_target_yaml="$(printf '%s' "$match_target" | sed "s/'/''/g")"
				for d in \
					gvt1.com gvt2.com gvt3.com xn--ngstr-lra8j.com \
					chatgpt.com openai.com oaistatic.com oaiusercontent.com
				do
					printf "  - 'DOMAIN-SUFFIX,%s,%s'\n" "$d" "$match_target_yaml"
				done
				;;
		esac
	} > "$PREP_RULES"
	ruby_arr_head_add_file "$CONFIG_FILE" "['rules']" "$PREP_RULES" "['rules']"

	# Prefer current WAN ISP IPv4 DNS for Apple Store/CDN domains so downloads hit nearby metro ISP caches
	WAN_RESOLV="${SR7410_WAN_RESOLV:-/tmp/resolv.conf.d/resolv.conf.auto}"
	if [ -r "$WAN_RESOLV" ] && command -v ruby_merge_hash >/dev/null 2>&1; then
		isp_dns_arr=""
		isp_count=0
		for ns in $(awk '$1=="nameserver" && $2 ~ /^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$/ {print $2}' "$WAN_RESOLV"); do
			case "$ns" in
				127.*|0.0.0.0|1.1.1.1|1.0.0.1|8.8.8.8|8.8.4.4|9.9.9.9|149.112.112.112|208.67.222.222|208.67.220.220)
					continue
					;;
			esac
			case "$isp_dns_arr" in
				*"'$ns'"*) continue ;;
			esac
			isp_dns_arr="${isp_dns_arr:+$isp_dns_arr,}'$ns'"
			isp_count=$((isp_count + 1))
			[ "$isp_count" -ge 2 ] && break
		done
		if [ -n "$isp_dns_arr" ]; then
			apple_policy=""
			for d in \
				iosapps.itunes.apple.com osxapps.itunes.apple.com \
				updates.cdn-apple.com swcdn.apple.com \
				'+.apps.apple.com' '+.mzstatic.com' \
				'+.aaplimg.com' '+.cdn-apple.com' '+.phobos.apple.com'
			do
				apple_policy="${apple_policy:+$apple_policy,}'$d'=>[$isp_dns_arr]"
			done
			ruby_merge_hash "$CONFIG_FILE" "['dns']['nameserver-policy']" "$apple_policy"
		fi
	fi
fi

exit 0
