"""Build a native ucode fixture with all external operations stubbed."""
from pathlib import Path
import sys

source = Path(sys.argv[1]).read_text(encoding='utf-8')
source = source.replace("import { readfile, writefile, popen } from 'fs';", '')
source = source.replace("import { cursor } from 'uci';", '')
prefix = r'''
let fixture = json(ARGV[0]);
let commands = [], writes = [];
function popen(command, mode) {
    push(commands, command);
    if (fixture.no_process) return null;
    let output = fixture.output || '';
    let rc = fixture.rc || 0;
    if (index(command, 'uci changes ksmbd') == 0) output = fixture.changes || '';
    if (index(command, 'pidof ') == 0) { output = fixture.running ? '1' : '0'; rc = 0; }
    return { read: function() { return output; }, close: function() { return rc; } };
}
function cursor() { return { get: function(config, section, option) {
    if (config == 'network' && option == 'ipaddr') return '192.0.2.1';
    return null;
} }; }
function readfile(path) { die('Unexpected readfile: ' + path); }
function writefile(path, data) { push(writes, { path: path, data: data }); return fixture.write_failure ? null : length(data); }
function system(command) { die('Unexpected system: ' + command); }
'''
source = source.replace("return { 'luci.sr7410-extra': methods };", r'''
let result = methods[fixture.method].call({ args: fixture.args || {} });
printf("%J\n", { result: result, commands: commands, writes: writes });
''')
Path(sys.argv[2]).write_text(prefix + source, encoding='utf-8')
