"""Isolated server for browser assertions. Capture synthetic payloads only."""
import json
import sys
import threading
from pathlib import Path
sys.path[:0] = [str(Path(__file__).resolve().parents[i]) for i in (0,1)]
def loopback_only(event, args):
    if event == 'socket.connect' and args[1][0] != '127.0.0.1':
        blocked.append(event)
        raise PermissionError('Only the local test server is allowed')

blocked = []
sys.addaudithook(loopback_only)
from legacy_server import make_server

with make_server(0,start_empty=True) as server:
    receiver=server.transport.listener
    receiver.capture=True
    threading.Thread(target=server.serve_forever,args=(0.02,),daemon=True).start()
    print(server.server_port,flush=True)
    for command in sys.stdin:
        if command.strip() == 'audit':
            print(json.dumps(blocked),flush=True)
            continue
        print(json.dumps([dict(path=p,raw=raw.decode()) for p,raw,_ in receiver.records]),flush=True)
    server.shutdown()
