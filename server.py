#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Web Server (PWA + REST API) for Observatório Inteligente.
Zero external dependencies — runs with standard Python 3.
Accessible from PC (http://localhost:8765) and from Android on the same Wi-Fi!
"""

import os
import sys
import json
import socket
from http.server import HTTPServer, SimpleHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

sys.stdout.reconfigure(encoding="utf-8")

import db
import engine
import importer

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "static")


def get_local_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


class ObservatorioHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=STATIC_DIR, **kwargs)

    def send_json(self, obj, status=200):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(data)

    def read_json_body(self):
        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length) if length > 0 else b"{}"
        return json.loads(raw.decode("utf-8"))

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        if path == "/api/editions":
            cat = qs.get("category", ["ALL"])[0]
            return self.send_json({"editions": db.list_editions(category=cat)})

        if path == "/api/flashcards":
            return self.send_json({"flashcards": db.list_flashcards()})

        if path == "/api/profile":
            return self.send_json({"profile": db.get_cognitive_profile()})

        if path == "/api/settings":
            api_key = db.get_setting("gemini_api_key", "")
            return self.send_json({
                "has_api_key": bool(api_key),
                "api_key_preview": (api_key[:6] + "..." + api_key[-4:]) if len(api_key) > 12 else "",
                "primary_model": db.get_setting("primary_model", "gemini-2.5-pro"),
                "fallback_model": db.get_setting("fallback_model", "gemini-2.5-flash")
            })

        return super().do_GET()

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            body = self.read_json_body()

            if path == "/api/settings":
                if "gemini_api_key" in body and body["gemini_api_key"].strip():
                    db.set_setting("gemini_api_key", body["gemini_api_key"].strip())
                if "primary_model" in body:
                    db.set_setting("primary_model", body["primary_model"].strip())
                if "fallback_model" in body:
                    db.set_setting("fallback_model", body["fallback_model"].strip())
                return self.send_json({"ok": True})

            if path == "/api/generate":
                cat = body.get("category", "Brasil")
                res = engine.generate_observatorio(cat)
                return self.send_json({"ok": True, "result": res})

            if path == "/api/evaluate":
                res = engine.evaluate_inference_answer(
                    edition_id=body.get("edition_id"),
                    category=body.get("category", ""),
                    date_str=body.get("date", ""),
                    difficulty=body.get("difficulty", "medio"),
                    question=body.get("question", ""),
                    user_answer=body.get("user_answer", ""),
                    context_summary=body.get("context_summary", "")
                )
                return self.send_json({"ok": True, "evaluation": res})

            if path == "/api/ask":
                res = engine.ask_topic_deep_dive(
                    topic_title=body.get("topic_title", ""),
                    topic_context=body.get("topic_context", ""),
                    user_question=body.get("user_question", "")
                )
                return self.send_json({"ok": True, "result": res})

            if path == "/api/flashcards/review":
                res = db.review_flashcard(int(body["id"]), body.get("result", "hard"))
                return self.send_json({"ok": True, "card": res})

            if path == "/api/import-legacy":
                n = importer.import_legacy_reports()
                return self.send_json({"ok": True, "imported": n})

            return self.send_json({"ok": False, "error": "Rota não encontrada"}, status=404)
        except Exception as e:
            return self.send_json({"ok": False, "error": str(e)}, status=500)


def run_server(port=8765):
    db.init_db()
    if not db.list_editions(limit=1):
        n = importer.import_legacy_reports()
        print(f"[Init] {n} relatórios históricos importados automaticamente.")

    ip = get_local_ip()
    print("=" * 60)
    print("🚀 Observatório Inteligente iniciado!")
    print(f"💻 No PC:      http://localhost:{port}")
    print(f"📱 No Celular: http://{ip}:{port}  (no mesmo Wi-Fi)")
    print("=" * 60)
    server = HTTPServer(("0.0.0.0", port), ObservatorioHandler)
    server.serve_forever()


if __name__ == "__main__":
    run_server()
