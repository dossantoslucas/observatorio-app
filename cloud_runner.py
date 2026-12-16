#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Cloud Runner for GitHub Actions (Phase 2).
- Generates scheduled Observatórios (morning: Brasil + Geopolitica | evening: Mercado_Financeiro + Industria_e_Tecnologia)
- Exports static/data/editions.json and static/data/flashcards.json for instant GitHub Pages PWA loading.
"""

import os
import sys
import json
import time
import argparse
from datetime import datetime

sys.stdout.reconfigure(encoding="utf-8")

import db
import engine

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DATA_DIR = os.path.join(BASE_DIR, "static", "data")

SLOTS = {
    "morning": ["Brasil", "Geopolitica"],
    "evening": ["Mercado_Financeiro", "Industria_e_Tecnologia"],
    "all": ["Brasil", "Geopolitica", "Mercado_Financeiro", "Industria_e_Tecnologia"],
    "Brasil": ["Brasil"],
    "Geopolitica": ["Geopolitica"],
    "Mercado_Financeiro": ["Mercado_Financeiro"],
    "Industria_e_Tecnologia": ["Industria_e_Tecnologia"],
}


def export_static_json():
    os.makedirs(STATIC_DATA_DIR, exist_ok=True)
    editions = db.list_editions(category="ALL", limit=120)
    flashcards = db.list_flashcards()

    ed_path = os.path.join(STATIC_DATA_DIR, "editions.json")
    fc_path = os.path.join(STATIC_DATA_DIR, "flashcards.json")

    with open(ed_path, "w", encoding="utf-8") as f:
        json.dump({
            "updated_at": datetime.now().isoformat(),
            "editions": editions
        }, f, ensure_ascii=False, indent=2)

    with open(fc_path, "w", encoding="utf-8") as f:
        json.dump({
            "updated_at": datetime.now().isoformat(),
            "flashcards": flashcards
        }, f, ensure_ascii=False, indent=2)

    print(f"[Export] {len(editions)} edições e {len(flashcards)} flashcards exportados para static/data/.")


def main():
    parser = argparse.ArgumentParser(description="Observatório Inteligente Cloud Runner")
    parser.add_argument("--slot", choices=list(SLOTS.keys()) + ["export-only"], default="export-only")
    parser.add_argument("--force", action="store_true", help="Delete today's existing edition before regenerating from scratch")
    args = parser.parse_args()

    db.init_db()

    # Preserve existing static/data/editions.json if SQLite DB starts empty in cloud
    ed_path = os.path.join(STATIC_DATA_DIR, "editions.json")
    if not db.list_editions(limit=1) and os.path.exists(ed_path):
        try:
            with open(ed_path, "r", encoding="utf-8") as f:
                existing = json.load(f).get("editions", [])
            for ed in existing:
                db.save_edition(ed["category"], ed["date"], ed.get("mode", "diaria"), ed.get("title", ""), ed["data"])
            print(f"[CloudRunner] Restauradas {len(existing)} edições de static/data/editions.json.")
        except Exception as e:
            print(f"[CloudRunner] Aviso ao restaurar edições: {e}")

    # In GitHub Actions, read GEMINI_API_KEY from environment secret
    env_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if env_key:
        db.set_setting("gemini_api_key", env_key)

    if args.slot != "export-only":
        categories = SLOTS[args.slot]
        today_str = datetime.now().strftime("%Y-%m-%d")
        success_count = 0
        for idx, cat in enumerate(categories):
            if idx > 0:
                print("[CloudRunner] Aguardando 25s para respeitar limite RPM gratuito do Gemini...")
                time.sleep(25)
            if args.force:
                print(f"[CloudRunner] --force ativo: removendo edição anterior de {cat} ({today_str})...")
                db.delete_edition(cat, today_str)
            print(f"[CloudRunner] Gerando {cat}...")
            try:
                res = engine.generate_observatorio(cat)
                print(f"[CloudRunner] OK: {cat} ({res['date']}) via {res['model']}")
                success_count += 1
            except Exception as e:
                print(f"[CloudRunner] ERRO em {cat}: {e}")

        export_static_json()
        if success_count == 0:
            print("[CloudRunner] FALHA CRÍTICA: nenhum Observatório foi gerado neste run.")
            sys.exit(1)
        return

    export_static_json()


if __name__ == "__main__":
    main()
