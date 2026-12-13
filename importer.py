#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
Imports existing Markdown reports from C:\Users\dossa\Documents\Observatorios
into the SQLite database so the Observatório Inteligente app starts populated
with real historical editions and flashcards.
"""

import os
import re
import glob
import db

LEGACY_DIR = r"C:\Users\dossa\Documents\Observatorios"
CATEGORIES = ["Brasil", "Geopolitica", "Mercado_Financeiro", "Industria_e_Tecnologia"]


def parse_markdown_edition(cat, date_str, text):
    # Extract priming or executive summary
    priming = []
    m_prim = re.search(r"##\s*⚡?\s*Priming do Dia\s*\n((?:[\-\*•]\s+[^\n]+\n?)+)", text, re.IGNORECASE)
    if m_prim:
        for line in m_prim.group(1).splitlines():
            ln = re.sub(r"^[\-\*•]\s+", "", line.strip())
            if ln:
                priming.append(ln)
    else:
        m_sum = re.search(r"##\s*Resumo executivo\s*\n([^\n#]+)", text, re.IGNORECASE)
        if m_sum:
            priming.append(m_sum.group(1).strip())

    # Extract Painel de Leitura Rápida table
    panel_cols = []
    panel_rows = []
    m_panel = re.search(r"##\s*Painel de Leitura Rápida\s*\n((?:\|[^\n]+\n)+)", text, re.IGNORECASE)
    if m_panel:
        tlines = [ln.strip() for ln in m_panel.group(1).splitlines() if ln.strip().startswith("|")]
        for idx, ln in enumerate(tlines):
            if re.match(r"^\|[\s\-:|]+\|$", ln):
                continue
            cells = [c.strip() for c in ln.strip("|").split("|")]
            if not panel_cols:
                panel_cols = cells[:3]
            else:
                panel_rows.append(cells[:3])

    # Extract numbered topics
    topics = []
    topic_blocks = re.split(r"\n(?=##\s*\d+\.)", text)
    for blk in topic_blocks[1:]:
        lines = blk.strip().splitlines()
        if not lines:
            continue
        header = re.sub(r"^##\s*\d+\.\s*", "", lines[0]).strip()
        tag = "DESTAQUE"
        m_tag = re.match(r"\\?\[([^\]]+)\\?\]\s*(.*)", header)
        if m_tag:
            tag = m_tag.group(1).strip()
            header = m_tag.group(2).strip()
        body = "\n".join(lines[1:])

        def extract_sec(pattern):
            m = re.search(pattern, body, re.IGNORECASE)
            return m.group(1).strip() if m else ""

        fact = extract_sec(r"\*\*Fato[^*]*\*\*\s*([^\n]+)")
        mech = extract_sec(r"\*\*⚙️?[^*]*funciona[^*]*\*\*\s*([^\n]+)")
        analysis = extract_sec(r"\*\*Análise Crítica[^*]*\*\*\s*([^\n]+)")
        impact = extract_sec(r"\*\*Impacto Prático[^*]*\*\*\s*([^\n]+)")
        m_src = re.search(r"\[([^\]]+)\]\((https?://[^)]+)\)", body)

        if not fact:
            # Fallback to first non-empty paragraph
            paras = [p.strip() for p in body.split("\n\n") if p.strip() and not p.strip().startswith("Fonte")]
            fact = paras[0][:500] if paras else ""

        topics.append({
            "tag": tag,
            "title": header,
            "fact": fact,
            "mechanism": mech,
            "analysis": analysis,
            "impact": impact,
            "source_name": m_src.group(1) if m_src else "",
            "source_url": m_src.group(2) if m_src else ""
        })

    # Extract Radar de Memória
    memory_radar = []
    m_rad = re.search(r"##\s*🧠?\s*Radar de Memória[^\n]*\n+((?:[\-\*•]\s+[^\n]+\n?)+)", text, re.IGNORECASE)
    if m_rad:
        for ln in m_rad.group(1).splitlines():
            m_b = re.match(r"[\-\*•]\s+\*\*([^*]+)\*\*\s*[—\-:]\s*(.+)", ln.strip())
            if m_b:
                rest = m_b.group(2).strip()
                parts = re.split(r"\s*[—➔]\s*\*", rest, maxsplit=1)
                rule = parts[0].strip()
                status = parts[1].strip("* .") if len(parts) > 1 else ""
                memory_radar.append({"title": m_b.group(1).strip(), "rule": rule, "status": status})

    # Extract Inference Lab questions
    questions = []
    m_lab = re.search(r"##\s*🧠?\s*Laboratório de Inferências(.*)", text, re.IGNORECASE | re.DOTALL)
    if m_lab:
        lab_txt = m_lab.group(1)
        q_matches = re.findall(r"\*\*(\d+)\.\s*([^*]+)\*\*\s*([^\n]+(?:\n(?!\*\*\d+\.|---|###|\()[^\n]+)*)", lab_txt)
        levels = [("facil", "🟢 Nível 1 — Direto"), ("medio", "🟡 Nível 2 — Analítico"), ("dificil", "🔴 Nível 3 — Estratégico")]
        for i, (_, qlabel, qbody) in enumerate(q_matches[:3]):
            lvl, lbl = levels[min(i, 2)]
            questions.append({
                "level": lvl,
                "label": f"{lbl} ({qlabel.strip(': ')})",
                "question": qbody.strip(),
                "hint": ""
            })

    return {
        "subtitle": f"Edição Histórica Importada · {date_str}",
        "mode_label": "📚 Arquivo Histórico",
        "priming": priming,
        "panel_columns": panel_cols,
        "panel_rows": panel_rows,
        "topics": topics,
        "connections": [],
        "memory_radar": memory_radar,
        "agenda": [],
        "inference_lab": {
            "stage_note": "Estágio 2 — Cadeia de 2ª Ordem e Efeitos Colaterais",
            "questions": questions
        }
    }


def import_legacy_reports():
    db.init_db()
    count = 0
    for cat in CATEGORIES:
        cat_dir = os.path.join(LEGACY_DIR, cat)
        if not os.path.isdir(cat_dir):
            continue
        for md_path in sorted(glob.glob(os.path.join(cat_dir, "*.md"))):
            fname = os.path.basename(md_path)
            m_date = re.match(r"(\d{4}-\d{2}-\d{2})_", fname)
            if not m_date:
                continue
            date_str = m_date.group(1)
            with open(md_path, "r", encoding="utf-8") as f:
                text = f.read()
            parsed = parse_markdown_edition(cat, date_str, text)
            if parsed["topics"] or parsed["priming"]:
                db.save_edition(cat, date_str, "diaria", f"Observatório {cat.replace('_', ' ')} — {date_str}", parsed)
                count += 1
    return count


if __name__ == "__main__":
    n = import_legacy_reports()
    print(f"Importados {n} relatórios históricos para o banco do Observatório Inteligente.")
