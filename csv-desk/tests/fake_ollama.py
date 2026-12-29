"""Test fixture only. Provides no language generation."""
import json,sys
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
class Handler(BaseHTTPRequestHandler):
    def reply(self,data,status=200):
        self.send_response(status)
        self.send_header("Content-Type","application/json")
        self.end_headers()
        self.wfile.write(json.dumps(data).encode())
    def do_GET(self):
        assert self.path=="/api/tags"
        self.reply({"models":[] if '--missing' in sys.argv else [{"name":"qwen2.5:1.5b"}]})
    def do_POST(self):
        request=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        assert self.path=="/api/chat" and request["model"]=="qwen2.5:1.5b"
        if '--missing' in sys.argv:return self.reply({},404)
        msgs=request['messages']
        self.reply({"model":request["model"],"done":True,"message":{"content":"TRANSPORT TEST: "+str(len(msgs))+" "+msgs[-1]["content"]}})
ThreadingHTTPServer(("127.0.0.1",11434),Handler).serve_forever()
