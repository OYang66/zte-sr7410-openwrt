// SPDX-License-Identifier: Apache-2.0
// Bounded conntrack snapshot for rpcd. Never build the complete conntrack array.
import { open, readfile } from 'fs';

const MAX_ENTRIES = 256;
const MAX_SCANNED = 2048;
const MAX_BYTES = 98304;
const MAX_LINE = 4096;
const MAX_MSEC = 200;
const CACHE_MSEC = 10000;
let cached = null;
let cached_at = null;

function monotonic_msec() {
	let t = clock(true);
	return t ? t[0] * 1000 + t[1] / 1000000 : null;
}

function parse_entry(line) {
	if (length(line) > MAX_LINE || index(line, 'TIME_WAIT') != -1)
		return null;
	let m = match(line, /^(ipv[46]) +[0-9]+ +(\S+) +[0-9]+ +([0-9]+) /);
	if (!m)
		return null;
	let e = { layer3: m[1], layer4: m[2], timeout: +m[3], bytes: 0, packets: 0 };
	for (let kv in match(line, / (src|dst|sport|dport|bytes|packets)=(\S+)/g)) {
		let key = kv[1], value = kv[2];
		if (key == 'src' || key == 'dst') {
			if (length(value) > 45 || !match(value, /^[0-9a-fA-F:.]+$/))
				return null;
			e[key] ??= value;
		}
		else {
			if (!match(value, /^[0-9]+$/) || length(value) > 20)
				return null;
			if (key == 'bytes' || key == 'packets')
				e[key] += +value;
			else
				e[key] ??= +value;
		}
	}
	if (!e.src || !e.dst)
		return null;
	e.offloaded = index(line, '[OFFLOAD]') != -1 || index(line, '[HW_OFFLOAD]') != -1;
	return e;
}

export function conntrack_snapshot() {
	let started = monotonic_msec();
	if (cached && started != null && cached_at != null &&
	    started >= cached_at && started - cached_at < CACHE_MSEC)
		return { ...cached, cached: true };

	let raw_count = trim(readfile('/proc/sys/net/netfilter/nf_conntrack_count', 32) ?? '');
	let total = match(raw_count, /^[0-9]+$/) ? +raw_count : null;
	let snapshot = { result: [], total, limit: MAX_ENTRIES, scanned: 0,
		truncated: false, cached: false, available: false, reason: 'unavailable' };
	let fd = open('/proc/net/nf_conntrack', 'r');
	// Do not fall back to conntrack -L: that can trigger another full netlink dump.
	if (!fd)
		return snapshot;

	snapshot.available = true;
	snapshot.reason = 'complete';
	let bytes = 0;
	try {
		while (true) {
			if (snapshot.scanned >= MAX_SCANNED) {
				snapshot.truncated = true;
				snapshot.reason = 'scan_limit';
				break;
			}
			let now = monotonic_msec();
			if (started != null && now != null && now - started >= MAX_MSEC) {
				snapshot.truncated = true;
				snapshot.reason = 'time_limit';
				break;
			}
			let line = fd.read('line');
			if (!length(line))
				break;
			snapshot.scanned++;
			let e = parse_entry(line);
			if (!e)
				continue;
			let size = length(sprintf('%J', e));
			if (bytes + size > MAX_BYTES || length(snapshot.result) >= MAX_ENTRIES) {
				snapshot.truncated = true;
				snapshot.reason = 'reply_limit';
				break;
			}
			push(snapshot.result, e);
			bytes += size;
			if (length(snapshot.result) == MAX_ENTRIES) {
				snapshot.truncated = true;
				snapshot.reason = 'entry_limit';
				break;
			}
		}
	}
	catch (err) {
		snapshot.result = [];
		snapshot.available = false;
		snapshot.truncated = true;
		snapshot.reason = 'read_error';
	}
	fd.close();
	cached = snapshot;
	cached_at = monotonic_msec();
	return snapshot;
};
