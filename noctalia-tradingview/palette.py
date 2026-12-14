#!/usr/bin/env python3
"""Serve only the current Noctalia colour palette to TradingView."""
import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

PALETTE = Path(os.environ.get('NOCTALIA_PALETTE', Path.home() / '.var/app/io.github.lpd22664.acmterminal/config/io.github.lpd22664.acmterminal/theme.json'))

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        origin = self.headers.get('Origin', '')
        if self.path != '/palette' or origin not in ('https://www.tradingview.com', 'https://tradingview.com'):
            self.send_error(404)
            return
        try:
            colors = json.loads(PALETTE.read_text())['colors']
            required = ('background', 'surface', 'text', 'accent')
            import re
            if not all(isinstance(colors.get(k), str) and re.fullmatch(r'#[a-fA-F0-9]{6}', colors[k]) for k in required):
                raise ValueError('Invalid palette')
            body = json.dumps({k: colors[k] for k in required}).encode()
        except (OSError, ValueError, KeyError, TypeError):
            self.send_error(503, 'Palette unavailable')
            return
        self.send_response(200)
        self.send_header('Access-Control-Allow-Origin', origin)
        self.send_header('Vary', 'Origin')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass

if __name__ == '__main__':
    print('Noctalia palette: http://127.0.0.1:18765/palette', flush=True)
    HTTPServer(('127.0.0.1', 18765), Handler).serve_forever()
