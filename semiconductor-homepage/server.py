"""Static site plus shared, persistent puzzle count. Python 3, no dependencies."""
from contextlib import contextmanager
import argparse
import json
import os
from pathlib import Path
import sqlite3
import time
import uuid
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent
DB = Path(os.environ.get('PUZZLE_DB', str(ROOT / 'data' / 'puzzle.sqlite3')))
BLOCKS = {
    'dram': {'array', 'row', 'column', 'sense', 'io', 'control', 'refresh'},
    'soc': {'cpu', 'gpu', 'memory', 'interconnect', 'controller', 'io', 'accelerator'},
}


@contextmanager
def database():
    con = sqlite3.connect(DB, timeout=15)
    try:
        with con:
            yield con
    finally:
        con.close()


def initialize():
    DB.parent.mkdir(parents=True, exist_ok=True)
    with database() as con:
        con.execute('CREATE TABLE IF NOT EXISTS rounds (id TEXT PRIMARY KEY, type TEXT NOT NULL, created REAL NOT NULL, completed REAL)')


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def reply(self, status, body):
        payload = json.dumps(body, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        path = urlparse(self.path).path
        if path == '/api/count':
            with database() as con:
                count = con.execute('SELECT COUNT(*) FROM rounds WHERE completed IS NOT NULL').fetchone()[0]
            return self.reply(200, {'count': count})
        # Only explicitly public assets are served. No DB, source or directory listing.
        allowed = {'/', '/index.html', '/definition.html', '/types.html', '/products.html', '/process.html', '/future.html', '/game.html', '/style.css', '/game.css', '/game.js', '/counter.js'}
        if path not in allowed:
            return self.reply(404, {'error': 'not_found'})
        super().do_GET()

    def do_POST(self):
        path = urlparse(self.path).path
        if path not in {'/api/round', '/api/complete'}:
            return self.reply(404, {'error': 'not_found'})
        try:
            size = int(self.headers.get('Content-Length', '0'))
            if not 0 < size <= 4096:
                raise ValueError()
            if self.headers.get('Content-Type', '').split(';')[0] != 'application/json':
                raise ValueError()
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict):
                raise ValueError()
        except (ValueError, TypeError):
            return self.reply(400, {'error': 'invalid_request'})
        if path == '/api/round':
            kind = data.get('type')
            if not isinstance(kind, str) or kind not in BLOCKS:
                return self.reply(400, {'error': 'invalid_type'})
            round_id = str(uuid.uuid4())
            with database() as con:
                con.execute('INSERT INTO rounds VALUES (?,?,?,NULL)', (round_id, kind, time.time()))
            return self.reply(201, {'roundId': round_id})
        round_id = data.get('roundId')
        if not isinstance(round_id, str):
            return self.reply(400, {'error': 'invalid_round'})
        with database() as con:
            con.execute('BEGIN IMMEDIATE')
            row = con.execute('SELECT type,completed FROM rounds WHERE id=?', (round_id,)).fetchone()
            if not row:
                return self.reply(404, {'error': 'unknown_round'})
            placements = data.get('placements')
            expected = BLOCKS[row[0]]
            if not isinstance(placements, dict) or set(placements) != expected or any(placements[key] != key for key in expected):
                return self.reply(400, {'error': 'incomplete_puzzle'})
            con.execute('UPDATE rounds SET completed=? WHERE id=? AND completed IS NULL', (time.time(), round_id))
            count = con.execute('SELECT COUNT(*) FROM rounds WHERE completed IS NOT NULL').fetchone()[0]
            con.commit()
        return self.reply(200, {'count': count})


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=int(os.environ.get('PORT', '8000')))
    args = parser.parse_args()
    initialize()
    print(f'Homepage: http://{args.host}:{args.port}/index.html', flush=True)
    ThreadingHTTPServer((args.host, args.port), Handler).serve_forever()
