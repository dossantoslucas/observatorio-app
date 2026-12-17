#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Cloud Runner for GitHub Actions (Phase 2 — Incremental Multi-Window Hydrogen Engine).
- Uses unified Brasília timezone (BRT, UTC-3).
- Incremental Smart-Fill: skips categories that already have today's gemini-4-hydrogen edition (unless --force is passed),
  saving 100% of quota/retries for missing categories across multiple daily off-peak windows!
- Safe atomic overwrite: NEVER deletes an existing edition before a new one succeeds.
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
    db.scrub_secrets()
    os.makedirs(STATIC_DATA_DIR, exist_ok=True)
    editions = db.list_editions(category="ALL", limit=300)
    flashcards = db.list_flashcards()

    ed_path = os.path.join(STATIC_DATA_DIR, "editions.json")
    fc_path = os.path.join(STATIC_DATA_DIR, "flashcards.json")
    now_iso = datetime.now(engine.BRT).isoformat()

    with open(ed_path, "w", encoding="utf-8") as f:
        json.dump({
            "updated_at": now_iso,
            "editions": editions
        }, f, ensure_ascii=False, indent=2)

    with open(fc_path, "w", encoding="utf-8") as f:
        json.dump({
            "updated_at": now_iso,
            "flashcards": flashcards
        }, f, ensure_ascii=False, indent=2)

    print(f"[Export] {len(editions)} edições e {len(flashcards)} flashcards exportados para static/data/.")


def main():
    parser = argparse.ArgumentParser(description="Observatório Inteligente Cloud Runner")
    parser.add_argument("--slot", choices=list(SLOTS.keys()) + ["export-only"], default="export-only")
    parser.add_argument("--force", action="store_true", help="Force regeneration even if today's Hydrogen edition already exists")
    args = parser.parse_args()

    db.init_db()
    db.scrub_secrets()

    # Sync any editions present in static/data/editions.json that might be missing in SQLite
    ed_path = os.path.join(STATIC_DATA_DIR, "editions.json")
    if os.path.exists(ed_path):
        try:
            existing_keys = {(e["category"], e["date"]) for e in db.list_editions(category="ALL", limit=500)}
            with open(ed_path, "r", encoding="utf-8") as f:
                json_eds = json.load(f).get("editions", [])
            restored = 0
            for ed in json_eds:
                if (ed["category"], ed["date"]) not in existing_keys:
                    db.save_edition(ed["category"], ed["date"], ed.get("mode", "diaria"), ed.get("title", ""), ed["data"])
                    restored += 1
            if restored:
                print(f"[CloudRunner] Sincronizadas {restored} edições de static/data/editions.json para o SQLite.")
        except Exception as e:
            print(f"[CloudRunner] Aviso ao sincronizar edições: {e}")

    if args.slot == "export-only":
        export_static_json()
        return

    categories = SLOTS[args.slot]
    today_str = datetime.now(engine.BRT).strftime("%Y-%m-%d")

    # Filter out categories that ALREADY have today's gemini-4-hydrogen edition (unless --force)
    pending = []
    skipped_done = 0
    for cat in categories:
        if not args.force and engine.has_today_hydrogen_edition(cat, today_str):
            print(f"[CloudRunner] SKIP: {cat} ({today_str}) já está completo com gemini-4-hydrogen!")
            skipped_done += 1
        else:
            pending.append(cat)

    if not pending:
        print(f"[CloudRunner] Todos os {skipped_done} Observatório(s) solicitados de hoje ({today_str}) já estão prontos com gemini-4-hydrogen. Nada a fazer!")
        return

    success_count = 0
    for idx, cat in enumerate(pending):
        if idx > 0:
            print("[CloudRunner] Aguardando 65s para reset completo da janela RPM/TPM gratuita do Gemini...")
            time.sleep(65)
        print(f"[CloudRunner] Gerando {cat} ({today_str}) [force={args.force}]...")
        try:
            res = engine.generate_observatorio(cat, force=args.force)
            print(f"[CloudRunner] OK: {cat} ({res['date']}) via {res['model']}")
            success_count += 1
        except engine.DailyQuotaExhaustedError as e:
            print(f"[CloudRunner] PARADA IMEDIATA — {e}")
            break
        except Exception as e:
            print(f"[CloudRunner] ERRO em {cat}: {e}")

    if success_count > 0:
        export_static_json()
        print(f"[CloudRunner] Concluído: {success_count}/{len(pending)} gerados nesta janela ({skipped_done} já estavam prontos).")
        return

    print(f"[CloudRunner] FALHA CRÍTICA: 0/{len(pending)} Observatórios pendentes puderam ser gerados nesta janela.")
    sys.exit(1)


if __name__ == "__main__":
    main()
