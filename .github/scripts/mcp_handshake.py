"""Start an MCP server over stdio, list its tools, call `guide`, then have ops_find add tools and see the list grow:
python mcp_handshake.py <min_tools> <cmd> [args...]"""
import json
import subprocess
import sys
import time

min_tools, cmd = int(sys.argv[1]), sys.argv[2:]
p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding='utf8')


def send(msg):
    p.stdin.write(json.dumps(msg) + '\n')
    p.stdin.flush()


notes = []


def recv(want):
    """The reply to request `want`; notifications on the way are kept in notes."""
    while True:
        line = p.stdout.readline()
        if not line:
            sys.exit('server closed its stdout')
        if line.lstrip().startswith('{'):
            msg = json.loads(line)
            if msg.get('id') == want:
                return msg
            notes.append(msg.get('method'))


t = time.time()
send({'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {
    'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': 'ci', 'version': '0'}}})
print('initialize', recv(1)['result']['serverInfo'], f'{time.time() - t:.1f}s')
send({'jsonrpc': '2.0', 'method': 'notifications/initialized'})
send({'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'})
tools = recv(2)['result']['tools']
print(len(tools), 'tools')
send({'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call', 'params': {'name': 'guide', 'arguments': {'project': '.'}}})
guide = recv(3)['result']
send({'jsonrpc': '2.0', 'id': 4, 'method': 'tools/call', 'params': {'name': 'ops_find',
                                                                    'arguments': {'need': 'queue a loop live'}}})
found = recv(4)['result']
send({'jsonrpc': '2.0', 'id': 5, 'method': 'tools/list'})
after = recv(5)['result']['tools']
print(len(after), 'tools after ops_find; notifications:', notes)
p.kill()
assert len(tools) >= min_tools, f'expected at least {min_tools} tools'
assert not guide.get('isError') and 'ismail' in guide['content'][0]['text'], guide
assert not found.get('isError') and 'live_queue' in found['content'][0]['text'], found
if len(tools) < len(after):                     # a server that starts with the core tools: ops_find added some
    assert 'notifications/tools/list_changed' in notes, notes
    assert 'live_queue' in {t['name'] for t in after} - {t['name'] for t in tools}
else:                                           # one that lists every op from the start
    assert 'live_queue' in {t['name'] for t in tools}
print('ok')
