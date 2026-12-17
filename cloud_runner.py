#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Cloud Runner for GitHub Actions (Phase 3 — Dual-Quota 10-Window Precision Engine).
- Brasil & Geopolitica -> EXCLUSIVELY gemini-4-hydrogen (dedicated 20 req/day quota, 10 post-reset single-shot windows + 2 pre-reset bonus windows).
- Mercado_Financeiro & Industria_e_Tecnologia -> EXCLUSIVELY gemini-3.8-flash (separate 20 req/day quota, native thinking=True).
- Runs 3.8 Flash pending categories first (~40s) and exports immediately after EACH successful category so partial wins are never lost.
- Only waits 65s RPM reset between two calls of the SAME model (zero wasted sleep when switching from 3.8 Flash to Hydrogen).
"""

import os
import sys
import json
import time
import argparse
from datetime import datetime

sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)

import db
import engine

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DATA_DIR = os.path.join(BASE_DIR, "static", "data")

SLOTS = {
    "hydrogen": ["Brasil", "Geopolitica"],
    "flash": ["Mercado_Financeiro", "Industria_e_Tecnologia"],
    "morning": ["Brasil", "Geopolitica"],
    "evening": ["Mercado_Financeiro", "Industria_e_Tecnologia"],
    "all": ["Mercado_Financeiro", "Industria_e_Tecnologia", "Brasil", "Geopolitica"],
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
    parser.add_argument("--force", action="store_true", help="Force regeneration even if today's target edition already exists")
    parser.add_argument("--single-shot", action="store_true", help="1 attempt per pending category (used by the 10 scheduled off-peak windows)")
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
    max_attempts = 1 if args.single_shot else 2

    # Filter out categories that ALREADY have today's assigned target model edition (unless --force)
    pending = []
    skipped_done = 0
    for cat in categories:
        target_m = engine.CATEGORY_TARGET_MODEL.get(cat, "gemini-4-hydrogen")
        if not args.force and engine.has_today_target_edition(cat, today_str):
            print(f"[CloudRunner] SKIP: {cat} ({today_str}) já está completo com {target_m}!")
            skipped_done += 1
        else:
            pending.append(cat)

    if not pending:
        print(f"[CloudRunner] Todos os {skipped_done} Observatório(s) solicitados de hoje ({today_str}) já estão prontos nos seus modelos alvo. Nada a fazer!")
        return

    success_count = 0
    exhausted_models = set()
    last_attempted_model = None

    for cat in pending:
        target_m = engine.CATEGORY_TARGET_MODEL.get(cat, "gemini-4-hydrogen")
        if target_m in exhausted_models:
            print(f"[CloudRunner] PULANDO {cat}: cota diária de 20 req/dia do {target_m} já esgotada até 05h00 BRT.")
            continue

        if last_attempted_model == target_m:
            print(f"[CloudRunner] Aguardando 65s para reset da janela RPM/TPM por minuto do {target_m}...")
            time.sleep(65)

        print(f"[CloudRunner] Gerando {cat} ({today_str}) -> {target_m} [tentativas={max_attempts}, force={args.force}]...")
        last_attempted_model = target_m
        try:
            res = engine.generate_observatorio(cat, force=args.force, max_attempts=max_attempts)
            print(f"[CloudRunner] OK: {cat} ({res['date']}) via {res['model']}")
            success_count += 1
            # Export immediately after each success so partial progress is always persisted on disk
            export_static_json()
        except engine.DailyQuotaExhaustedError as e:
            print(f"[CloudRunner] COTA DIÁRIA ESGOTADA ({target_m}) — {e}")
            exhausted_models.add(target_m)
        except Exception as e:
            print(f"[CloudRunner] ERRO em {cat} ({target_m}): {e}")

    if success_count > 0:
        print(f"[CloudRunner] Concluído: {success_count}/{len(pending)} gerados nesta janela ({skipped_done} já estavam prontos).")
        return

    print(f"[CloudRunner] Nenhum dos {len(pending)} Observatórios pendentes completou nesta janela (aguardando próxima janela fora de pico).")
    sys.exit(1)


if __name__ == "__main__":
    main()
