#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Gemini Intelligence Engine for Observatório Inteligente.
Uses Gemini REST API directly (zero external dependencies) with:
- Google Search Grounding for live, verified primary sources
- Automatic primary -> fallback model resilience (e.g. gemini-2.5-pro -> gemini-2.5-flash)
- Calendar cadence detection (diaria, sabado_sintese, domingo_auditoria, balanco_mensal)
- Strict JSON structured output for mobile-first UI rendering
- Adaptive Inference Lab evaluator & Cognitive Profile updater
"""

import os
import json
import re
import calendar
import urllib.request
import urllib.error
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
import sys
import db

sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)

BRT = timezone(timedelta(hours=-3))

RSS_FEEDS = {
    "Brasil": [
        "https://www12.senado.leg.br/noticias/rss",
        "https://www.camara.leg.br/noticias/rss/dinamico/POLITICA",
        "https://g1.globo.com/rss/g1/politica/"
    ],
    "Geopolitica": [
        "https://g1.globo.com/rss/g1/mundo/",
        "https://feeds.bbci.co.uk/news/world/rss.xml",
        "https://feeds.bbci.co.uk/portuguese/rss.xml"
    ],
    "Mercado_Financeiro": [
        "https://www.infomoney.com.br/mercados/feed/",
        "https://www.infomoney.com.br/onde-investir/feed/",
        "https://g1.globo.com/rss/g1/economia/"
    ],
    "Industria_e_Tecnologia": [
        "https://techcrunch.com/feed/",
        "https://g1.globo.com/rss/g1/tecnologia/",
        "https://www.infomoney.com.br/business/feed/"
    ]
}


def fetch_live_market_quotes():
    """Fetches real market quotes (Ibovespa, USD/BRL, Brent, S&P 500) from Yahoo Finance open chart API."""
    tickers = [
        ("^BVSP", "Ibovespa", "pts"),
        ("USDBRL=X", "Dólar (USD/BRL)", "R$"),
        ("BZ=F", "Petróleo Brent", "US$"),
        ("^GSPC", "S&P 500", "pts")
    ]
    lines = []
    for sym, label, unit in tickers:
        try:
            url = f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?range=5d&interval=1d"
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            meta = data["chart"]["result"][0]["meta"]
            price = meta.get("regularMarketPrice")
            prev = meta.get("chartPreviousClose") or meta.get("previousClose")
            if price is not None:
                chg = ((price - prev) / prev * 100.0) if prev else 0.0
                sign = "+" if chg >= 0 else ""
                if unit == "pts":
                    val_str = f"{price:,.0f} pts".replace(",", ".")
                else:
                    val_str = f"{unit} {price:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
                lines.append(f"- {label}: {val_str} ({sign}{chg:.2f}%)")
        except Exception:
            continue
    return "\n".join(lines)


def fetch_article_text(url, max_chars=8000):
    """Fetches and extracts readable paragraph text from an article URL so the AI has full details (numbers, rules, exceptions)."""
    if not url or not url.startswith("http"):
        return ""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
        with urllib.request.urlopen(req, timeout=8) as resp:
            html = resp.read().decode("utf-8", errors="ignore")
        # Remove scripts/styles
        html = re.sub(r"<(script|style|noscript)[^>]*>.*?</\1>", " ", html, flags=re.DOTALL | re.IGNORECASE)
        # Extract <p> blocks
        paras = re.findall(r"<p[^>]*>(.*?)</p>", html, flags=re.DOTALL | re.IGNORECASE)
        clean_paras = []
        for p in paras:
            txt = re.sub(r"<[^>]+>", "", p)
            txt = re.sub(r"\s+", " ", txt).strip()
            if len(txt) > 55:
                clean_paras.append(txt)
        joined = " ".join(clean_paras)
        return joined[:max_chars]
    except Exception:
        return ""


def fetch_google_news_cross_sources(topic_title, max_items=3):
    """Round 2 research: cross-checks a headline via Google News RSS (100% free, zero 429) to gather multiple perspectives/numbers."""
    try:
        # Take first 8 meaningful words of the title as search query
        q = " ".join(re.findall(r"[A-Za-zÀ-ÿ0-9/]+", topic_title)[:8])
        if not q:
            return ""
        url = f"https://news.google.com/rss/search?q={urllib.parse.quote(q)}&hl=pt-BR&gl=BR&ceid=BR:pt-419"
        req = urllib.request.Request(url, headers={"User-Agent": "ObservatorioInteligente/1.0"})
        with urllib.request.urlopen(req, timeout=8) as resp:
            xml_data = resp.read()
        root = ET.fromstring(xml_data)
        extras = []
        for item in root.findall(".//item")[:max_items]:
            t = (item.findtext("title") or "").strip()
            pub = (item.findtext("pubDate") or "").strip()
            if t:
                extras.append(f"  * [Fonte cruzada] {t} ({pub})")
        return "\n".join(extras)
    except Exception:
        return ""


def fetch_rss_news(category, max_items=15):
    """Fetches real-time headlines, full article bodies (up to 8000 chars), AND Google News cross-sources."""
    urls = RSS_FEEDS.get(category, [])
    items = []
    for url in urls:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "ObservatorioInteligente/1.0"})
            with urllib.request.urlopen(req, timeout=12) as resp:
                xml_data = resp.read()
            root = ET.fromstring(xml_data)
            for item in root.findall(".//item")[:6]:
                title = (item.findtext("title") or "").strip()
                link = (item.findtext("link") or "").strip()
                desc = re.sub(r"<[^>]+>", "", (item.findtext("description") or "")).strip()[:320]
                if title:
                    body = fetch_article_text(link, max_chars=8000) if len(items) < 12 else ""
                    detail = body if len(body) > len(desc) else desc
                    cross = fetch_google_news_cross_sources(title, max_items=3) if len(items) < 5 else ""
                    cross_block = f"\nFontes cruzadas (Google Notícias):\n{cross}" if cross else ""
                    items.append(f"### {title}\nFonte: {link}\nConteúdo: {detail}{cross_block}")
        except Exception:
            continue
        if len(items) >= max_items:
            break
    return "\n\n".join(items[:max_items])

CATEGORY_META = {
    "Brasil": {
        "label": "🇧🇷 Brasil",
        "scope": "EXCLUSIVAMENTE Política institucional brasileira (Congresso, Senado, Câmara, Executivo, STF), política fiscal, orçamento e reforma tributária. PROIBIDO incluir notícias de clima, meio ambiente, esportes ou inovação/tecnologia (que pertencem ao Observatório Indústria e Tecnologia).",
        "sources": "Agência Senado, Agência Câmara, G1 Política, Ministério da Fazenda, Banco Central, STF.",
        "panel_cols": ["Fato / Medida", "Situação Hoje", "Impacto Prático"]
    },
    "Geopolitica": {
        "label": "🌍 Geopolítica",
        "scope": "Conflitos estratégicos, sanções internacionais, rotas energéticas/marítimas, diplomacia entre grandes potências (EUA, China, Rússia, UE, Oriente Médio) e reflexos no Brasil.",
        "sources": "Reuters, AP, Gov.uk, Conselho da União Europeia, Departamento de Estado/Tesouro dos EUA, AIE.",
        "panel_cols": ["Foco Geopolítico", "Dado / Marco", "Leitura Prática"]
    },
    "Mercado_Financeiro": {
        "label": "📈 Mercado Financeiro",
        "scope": "EXCLUSIVAMENTE Bolsa de Valores (Ibovespa, ações em destaque, S&P 500), câmbio (Dólar), juros (Selic/CDI, curva DI), inflação (IPCA) e fluxo de investidores. PROIBIDO incluir notícias de inovação, projetos governamentais de tecnologia (ex.: Funttel) ou política partidária pura.",
        "sources": "Cotações ao vivo (Yahoo Finance/B3), InfoMoney Mercados, G1 Economia.",
        "panel_cols": ["Indicador", "Cotação / Dado", "Leitura Prática"]
    },
    "Industria_e_Tecnologia": {
        "label": "⚙️ Indústria e Inovação",
        "scope": "EXCLUSIVAMENTE investimentos industriais, tecnologia, IA, semicondutores, data centers, energia industrial, fábricas, telecomunicações e inovação produtiva. PROIBIDO política partidária ou cotações do Ibovespa.",
        "sources": "TechCrunch, G1 Tecnologia, InfoMoney Business.",
        "panel_cols": ["Setor / Ator", "Dado / Marco", "Leitura Prática"]
    }
}

STAGES = {
    1: "Mecanismo e Causa Direta",
    2: "Cadeia de 2ª Ordem e Efeitos Colaterais",
    3: "Assimetrias, Incentivos e Falácias",
    4: "Cruzamento Sistêmico",
    5: "Pensamento Probabilístico e Invalidação"
}


def detect_calendar_mode(dt=None):
    dt = dt or datetime.now(BRT)
    last_day = calendar.monthrange(dt.year, dt.month)[1]
    if dt.day == last_day:
        return "balanco_mensal", "📊 Balanço Mensal Macro"
    wd = dt.weekday()  # 5=Sat, 6=Sun
    if wd == 5:
        return "sabado_sintese", "🧩 Síntese Semanal & Conexões"
    if wd == 6:
        return "domingo_auditoria", "🔎 Auditoria Semanal & Preparação"
    return "diaria", "⚡ Edição Diária"


MODEL_RANK = {
    "gemini-4-argon": 6,
    "gemini-4-neon": 5,
    "gemini-4-hydrogen": 4,
    "gemini-3.8-flash": 3,
}
MODEL_LADDER = [
    "gemini-4-argon",
    "gemini-4-neon",
    "gemini-4-hydrogen",
    "gemini-3.8-flash",
]

# Exclusive per-category model assignment:
# - Brasil & Geopolitica: 100% gemini-4-hydrogen (dedicated 20 req/day quota)
# - Mercado_Financeiro & Industria_e_Tecnologia: 100% gemini-3.8-flash (separate 20 req/day quota, thinking=True)
CATEGORY_TARGET_MODEL = {
    "Brasil": "gemini-4-hydrogen",
    "Geopolitica": "gemini-4-hydrogen",
    "Mercado_Financeiro": "gemini-3.8-flash",
    "Industria_e_Tecnologia": "gemini-3.8-flash",
}

# Conservative USD per 1M tokens pricing table (Input / Output) + BRL safety rate
MODEL_PRICING_USD_PER_1M = {
    "gemini-4-argon": (2.50, 10.00),
    "gemini-4-neon": (0.50, 2.00),
    "gemini-4-hydrogen": (0.15, 0.60),
    "gemini-3.8-flash": (0.15, 0.60),
    "gemini-3.5-flash": (0.15, 0.60),
    "gemini-3.5-flash-lite": (0.075, 0.30),
    "gemini-3.1-flash-lite": (0.075, 0.30),
}
USD_TO_BRL = 6.00
DEFAULT_MONTHLY_BUDGET_BRL = 15.00


def calc_cost_brl(model, in_tokens, out_tokens):
    in_price, out_price = MODEL_PRICING_USD_PER_1M.get(model, (0.30, 1.20))
    cost_usd = (in_tokens / 1_000_000.0) * in_price + (out_tokens / 1_000_000.0) * out_price
    return round(cost_usd, 6), round(cost_usd * USD_TO_BRL, 4)


def get_monthly_spend_brl(ym_prefix=None):
    ym = ym_prefix or datetime.now(BRT).strftime("%Y-%m")
    total = 0.0
    for ed in db.list_editions(category="ALL", limit=500):
        if (ed.get("date") or "").startswith(ym):
            usage = ed.get("data", {}).get("usage") or {}
            total += float(usage.get("cost_brl") or 0.0)
    return round(total, 4)


def check_monthly_budget_hard_stop():
    budget = float(db.get_setting("monthly_budget_brl", str(DEFAULT_MONTHLY_BUDGET_BRL)) or DEFAULT_MONTHLY_BUDGET_BRL)
    spent = get_monthly_spend_brl()
    if spent >= budget:
        raise RuntimeError(f"TRAVA DE ORÇAMENTO ATINGIDA: gasto mensal R$ {spent:.2f} >= limite R$ {budget:.2f}. Geração bloqueada para proteger seu orçamento.")


def get_existing_today_model_rank(category, date_str):
    """Returns the quality rank of the model that already generated today's edition, or -1 if none exists."""
    eds = db.list_editions(category=category, limit=5)
    for ed in eds:
        if ed["date"] == date_str:
            gen_by = ed.get("data", {}).get("generated_by", "")
            for m, rk in MODEL_RANK.items():
                if m in gen_by:
                    return rk
    return -1


def has_today_target_edition(category, date_str):
    """Returns True if today's edition for category already exists at or above its assigned target model."""
    target_model = CATEGORY_TARGET_MODEL.get(category, "gemini-4-hydrogen")
    target_rank = MODEL_RANK.get(target_model, 4)
    return get_existing_today_model_rank(category, date_str) >= target_rank


def has_today_hydrogen_edition(category, date_str):
    """Backward-compatible alias checking target model completion for category."""
    return has_today_target_edition(category, date_str)


class DailyQuotaExhaustedError(RuntimeError):
    """Raised when Google AI Studio Free Tier daily request quota (20 RPD for a specific model) is exhausted."""
    def __init__(self, message, model=""):
        super().__init__(message)
        self.model = model


def call_gemini(prompt, use_search=False, expect_json=True, target_model="gemini-4-hydrogen", max_attempts=2, return_usage=False):
    free_key = os.environ.get("GEMINI_API_KEY", "").strip() or db.get_setting("gemini_api_key", "").strip()
    paid_key = os.environ.get("GEMINI_PAID_API_KEY", "").strip() or db.get_setting("gemini_paid_api_key", "").strip()
    if not free_key and not paid_key:
        raise ValueError("Chave da Gemini API não configurada. Abra Configurações (⚙️) no app e cole sua chave gratuita do Google AI Studio.")

    max_attempts = max(1, int(max_attempts))
    free_keys = [k.strip() for k in free_key.split(",") if k.strip()] if free_key else []
    attempts = []
    for fk in free_keys:
        for retry_idx in range(max_attempts):
            attempts.append((fk, target_model, False, retry_idx))
    if paid_key:
        for retry_idx in range(2):
            attempts.append((paid_key, target_model, True, retry_idx))

    import time
    import random
    last_err = None
    wait_next = 0
    exhausted_free_keys = set()
    daily_quota_msg = None
    for api_key, model, is_paid, retry_idx in attempts:
        if not is_paid and api_key in exhausted_free_keys:
            continue
        if retry_idx > 0 and wait_next > 0:
            print(f"[Gemini] Aguardando {wait_next}s antes da tentativa {retry_idx + 1}/{max_attempts} em {model}...")
            time.sleep(wait_next)
            wait_next = 0
        if is_paid:
            check_monthly_budget_hard_stop()
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
        # Native temperature 1.0 for Gemini 4 and Gemini 3.8 thinking models
        temp = 1.0 if ("gemini-4" in model or "gemini-3.8" in model) else 0.35
        payload = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": temp,
                "maxOutputTokens": 24576
            }
        }
        if expect_json and not use_search:
            payload["generationConfig"]["responseMimeType"] = "application/json"
        if use_search:
            payload["tools"] = [{"google_search": {}}]

        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST"
        )
        try:
            # 300s (5 min) timeout: ample time for deep thinking without hanging the runner for 35m
            with urllib.request.urlopen(req, timeout=300) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            candidates = body.get("candidates", [])
            if not candidates:
                raise RuntimeError(f"Resposta vazia do modelo {model}.")
            parts = candidates[0].get("content", {}).get("parts", [])
            text = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
            if not text:
                text = "".join(p.get("text", "") for p in parts).strip()
            if not text:
                raise RuntimeError(f"Texto vazio retornado por {model}.")
            um = body.get("usageMetadata") or {}
            in_tok = int(um.get("promptTokenCount") or 0)
            out_tok = int(um.get("candidatesTokenCount") or 0) + int(um.get("thoughtsTokenCount") or 0)
            cost_usd, cost_brl = calc_cost_brl(model, in_tok, out_tok) if is_paid else (0.0, 0.0)
            usage = {
                "input_tokens": in_tok,
                "output_tokens": out_tok,
                "total_tokens": in_tok + out_tok,
                "cost_usd": cost_usd,
                "cost_brl": cost_brl,
                "tier": "paid" if is_paid else "free"
            }
            if return_usage:
                return text, model, usage
            return text, model
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="ignore")
            last_err = f"HTTP {e.code} ({model}/{'paid' if is_paid else 'free'}): {err_body[:600]}"
            print(f"[Gemini] Tentativa {retry_idx + 1}/{max_attempts} em {model} falhou com HTTP {e.code}")
            if e.code == 429:
                low_err = err_body.lower()
                if "requests per day" in low_err or "perday" in low_err:
                    m_retry = re.search(r"Please retry in ([^\.\"\n]+)", err_body)
                    retry_hint = m_retry.group(1) if m_retry else "após 05h00 BRT"
                    daily_quota_msg = f"Cota diária gratuita de 20 requisições/dia do {model} esgotada nesta chave (renova em {retry_hint} / 05h00 BRT)."
                    print(f"[Gemini] AVISO: {daily_quota_msg}")
                    exhausted_free_keys.add(api_key)
                    wait_next = 0
                    continue
                # Per-minute RPM/TPM quota window: wait full 65s reset
                wait_next = 65 + random.randint(2, 8)
            else:
                # Backoff for 503 high-demand spikes (only used when max_attempts > 1)
                wait_next = 50 + random.randint(2, 10)
            continue
        except Exception as e:
            last_err = f"({model}/{'paid' if is_paid else 'free'}): {str(e)}"
            print(f"[Gemini] Tentativa {retry_idx + 1}/{max_attempts} em {model} falhou: {e}")
            if "timed out" in str(e).lower():
                # Never immediately re-fire a 300s timed-out request in the same window; save RPD for next window!
                exhausted_free_keys.add(api_key)
                continue
            wait_next = 30
            continue

    if daily_quota_msg and not paid_key:
        raise DailyQuotaExhaustedError(daily_quota_msg, model=target_model)
    raise RuntimeError(f"Modelo {target_model} indisponível nesta janela ({last_err})")


def extract_json_block(text):
    text = text.strip()
    # Try direct parse
    try:
        return json.loads(text)
    except Exception:
        pass
    # Try fenced ```json ... ```
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.DOTALL)
    if m:
        return json.loads(m.group(1))
    # Try outermost braces
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        return json.loads(text[start:end + 1])
    raise ValueError("Não foi possível extrair JSON válido da resposta da IA.")


def agent_editor_in_chief(category, meta, date_br, mode_label, raw_headlines, recent_ctx):
    """Stage 1 (Editor-Chefe): Curates only high-impact, non-duplicate topics within scope and formulates investigative search queries."""
    prompt = f"""Você é o Editor-Chefe do Observatório {meta['label']} ({date_br} — {mode_label}).
ESCOPO EXCLUSIVO: {meta['scope']}
EDIÇÕES RECENTES (evite repetir sem fato novo): {recent_ctx or 'Nenhuma.'}

MANCHETES BRUTAS COLETADAS AGORA:
{raw_headlines}

Sua tarefa como Editor-Chefe:
1. Selecione APENAS os acontecimentos distintos de alto impacto real dentro do escopo exclusivo (quantidade livre: de 1 a 6; nunca divida o mesmo projeto/evento em dois tópicos; descarte ruído ou assuntos fora do escopo).
2. Para cada assunto escolhido, formule 2 consultas curtas de investigação (3 a 6 palavras) para buscar os detalhes que normalmente faltam nas manchetes (número exato da norma/PEC, limites, valores, exceções, quem ganha/quem paga).

Retorne APENAS JSON válido:
{{
  "selected_topics": [
    {{
      "headline": "Título da manchete escolhida",
      "source_url": "URL original da manchete",
      "why_it_matters": "Por que este fato importa de verdade",
      "investigation_queries": ["consulta 1", "consulta 2"]
    }}
  ]
}}"""
    raw, _ = call_gemini(prompt, use_search=False, expect_json=True)
    parsed = extract_json_block(raw)
    return parsed.get("selected_topics", [])


def agent_investigator(selected_topics):
    """Stage 2 (Investigador): Reads full primary articles (up to 8000 chars) + runs the Editor-Chefe's custom investigative queries."""
    dossiers = []
    for idx, t in enumerate(selected_topics[:6], 1):
        url = t.get("source_url", "")
        full_text = fetch_article_text(url, max_chars=8000)
        cross_notes = []
        for q in (t.get("investigation_queries") or [])[:2]:
            res = fetch_google_news_cross_sources(q, max_items=3)
            if res:
                cross_notes.append(f"Busca '{q}':\n{res}")
        dossier = (
            f"=== DOSSIÊ TÓPICO #{idx}: {t.get('headline', '')} ===\n"
            f"Por que importa: {t.get('why_it_matters', '')}\n"
            f"Fonte principal: {url}\n"
            f"Texto completo extraído:\n{full_text or '(texto completo indisponível; use as fontes cruzadas)'}\n"
            f"Investigações complementares:\n" + ("\n".join(cross_notes) or "(sem extras)")
        )
        dossiers.append(dossier)
    return "\n\n".join(dossiers)


def generate_observatorio(category, force=False, max_attempts=2):
    if category not in CATEGORY_META:
        raise ValueError(f"Categoria inválida: {category}")

    meta = CATEGORY_META[category]
    now = datetime.now(BRT)
    date_str = now.strftime("%Y-%m-%d")
    date_br = now.strftime("%d/%m/%Y")
    mode_code, mode_label = detect_calendar_mode(now)
    recent_ctx = db.get_recent_context(category, days=7)
    profile = db.get_cognitive_profile()
    blind_spots_txt = ", ".join(profile["blind_spots"]) if profile["blind_spots"] else "nenhum registrado ainda"

    # Deterministic Investigator (Python): collects full 8000-char primary articles + Google News cross-sources
    # Eliminates redundant 1st LLM call so gemini-4-hydrogen runs in 1 unified thinking pass (2x higher success rate, zero self-429!)
    investigated_dossier = fetch_rss_news(category, max_items=12)

    live_quotes = fetch_live_market_quotes() if category in ("Mercado_Financeiro", "Geopolitica") else ""
    quotes_block = f"\nCOTAÇÕES REAIS DE MERCADO COLETADAS AGORA (USE ESTES NÚMEROS EXATOS NO PAINEL):\n{live_quotes}\n" if live_quotes else ""

    # Unified Deep Thinking Pass (Editor-Chefe + Investigador + Analista inside Gemini 4 Hydrogen's native thinking engine)
    prompt = f"""Você acumula os papéis de **Editor-Chefe, Investigador e Analista Sênior** do **Observatório {meta['label']}** ({date_br} — Modo: {mode_label}).
Use seu raciocínio interno profundo para:
(A) Filtrar nos dossiês completos abaixo APENAS os acontecimentos distintos de alto impacto estrutural dentro do escopo exclusivo (quantidade dinâmica: 1 a 6 tópicos; NUNCA divida o mesmo projeto/PEC/evento em dois tópicos; descarte ruído ou assuntos fora do escopo);
(B) Cruzar os textos integrais (até 8.000 caracteres por matéria) e as fontes cruzadas do Google Notícias;
(C) Redigir uma análise clara, natural e de altíssima densidade informacional (cada frase carrega dado concreto, número, norma, prazo, exceção ou elo causal — zero frase de enchimento).
{quotes_block}
DOSSIÊS COMPLETOS COLETADOS AGORA ({date_br}):
{investigated_dossier}

HISTÓRICO RECENTE (evite repetir sem fato novo, mas mantenha explicação autossuficiente se um tema avançar):
{recent_ctx or 'Nenhuma edição anterior.'}

ESCOPO EXCLUSIVO: {meta['scope']}
PERFIL COGNITIVO DO LEITOR: Estágio {profile['current_stage']} ({profile['stage_name']}) | Pontos cegos a atacar: {blind_spots_txt}

DIRETRIZES ESSENCIAIS:
1. PARIDADE 1-PARA-1: Gere de 1 a 6 tópicos completos em `topics` conforme a relevância real do dia (sem duplicar o mesmo projeto em dois tópicos) e coloque em `priming` EXATAMENTE os mesmos temas na mesma ordem, trazendo identificador concreto e dado central.
2. PAINEL MOBILE (3 colunas: {meta['panel_cols']}): coeso e com cotações exatas quando disponíveis.
3. 3 BLOCOS POR NOTÍCIA (deixe `analysis` vazio `""`):
   - `fact` (Síntese da Notícia — 5W1H completo com números, norma, quem decidiu e estágio atual);
   - `mechanism` (Como funciona na prática — antes -> o que muda -> quem entra/fica de fora, limites e exceções; aponte abertamente qualquer lacuna não informada nas fontes);
   - `impact` (Impacto Prático e Ponto de Atenção — quem ganha, quem paga a conta, incentivo/barganha oculta e efeito de 2ª ordem em 3-6 meses; zero clichês).
4. MICRO-TRADUÇÃO: explique jargões técnicos pesados entre parênteses (4 a 7 palavras).
5. RADAR DE MEMÓRIA: 3 a 4 fatos estruturais duradouros (sem placares ou feriados).
6. LABORATÓRIO DE INFERÊNCIAS: 3 perguntas ("facil", "medio", "dificil") 100% ancoradas nos números e direção REAIS desta edição (nunca invente cenários opostos à realidade do dia nem cobre o que não foi explicado).

RETORNE EXCLUSIVAMENTE UM JSON VÁLIDO:
{{
  "subtitle": "{mode_label} · {date_br}",
  "priming": ["**Identificador:** dado central objetivo"],
  "panel_columns": {json.dumps(meta['panel_cols'], ensure_ascii=False)},
  "panel_rows": [["Coluna 1", "Coluna 2", "Coluna 3"]],
  "topics": [
    {{
      "tag": "ALTO IMPACTO",
      "title": "Título direto e específico",
      "fact": "Síntese 5W1H completa...",
      "mechanism": "Como funciona na prática...",
      "analysis": "",
      "impact": "Quem ganha, quem paga, ponto de atenção e 2ª ordem...",
      "source_name": "Nome da fonte primária",
      "source_url": "https://..."
    }}
  ],
  "connections": ["Conexão causal entre temas do dia"],
  "memory_radar": [{{"title": "Fato Estrutural", "rule": "Regra e número central", "status": "Estágio atual"}}],
  "agenda": [{{"date": "DD/MM", "event": "Apenas eventos com data confirmada"}}],
  "inference_lab": {{
    "stage_note": "Estágio {profile['current_stage']} — {profile['stage_name']}",
    "questions": [
      {{"level": "facil", "label": "🟢 Nível 1 — Direto (Mecanismo e 1ª Ordem)", "question": "...", "hint": ""}},
      {{"level": "medio", "label": "🟡 Nível 2 — Analítico (2ª Ordem / Ponto Cego)", "question": "...", "hint": ""}},
      {{"level": "dificil", "label": "🔴 Nível 3 — Estratégico (Cruzamento Sistêmico)", "question": "...", "hint": ""}}
    ]
  }}
}}"""

    target_model = CATEGORY_TARGET_MODEL.get(category, "gemini-4-hydrogen")
    target_rank = MODEL_RANK.get(target_model, 4)
    existing_rank = get_existing_today_model_rank(category, date_str)
    if not force and existing_rank >= target_rank:
        raise RuntimeError(f"A edição de hoje de {category} já está pronta com {target_model}. Marque 'Forçar recriação do zero' se quiser substituí-la.")

    raw_text, used_model, usage = call_gemini(
        prompt,
        use_search=False,
        expect_json=True,
        target_model=target_model,
        max_attempts=max_attempts,
        return_usage=True
    )
    data = extract_json_block(raw_text)
    # Enforce 1-to-1 priming parity safeguard in Python as well
    topics_list = data.get("topics") or []
    priming_list = data.get("priming") or []
    if len(priming_list) > len(topics_list) and len(topics_list) > 0:
        data["priming"] = priming_list[:len(topics_list)]
    data["generated_by"] = f"agentic-hydrogen ({used_model})" if "hydrogen" in used_model else f"agentic ({used_model})"
    data["mode_label"] = mode_label
    data["usage"] = usage

    title = f"Observatório {meta['label']} — {date_br}"
    db.save_edition(category, date_str, mode_code, title, data)
    return {"category": category, "date": date_str, "model": used_model, "data": data}


def evaluate_inference_answer(edition_id, category, date_str, difficulty, question, user_answer, context_summary):
    profile = db.get_cognitive_profile()
    prompt = f"""Você é um mentor analítico rigoroso e construtivo (sem gamificação, sem linguagem de jogo).
Avalie a resposta do leitor a uma questão do Laboratório de Inferências.

CONTEXTO REAL DA EDIÇÃO ({category} - {date_str}):
{context_summary[:3000]}

PERGUNTA ({difficulty}):
{question}

RESPOSTA DO LEITOR:
{user_answer}

PERFIL ATUAL DO LEITOR:
- Estágio Atual: {profile['current_stage']} ({profile['stage_name']})
- Pontos cegos anteriores: {profile['blind_spots']}

RETORNE EXCLUSIVAMENTE UM JSON VÁLIDO:
{{
  "score": 8.5,
  "what_was_strong": "O que o leitor acertou na lógica causal (direto e honesto).",
  "missing_piece": "Qual mecanismo ou variável faltou considerar.",
  "model_explanation": "Explicação concisa e cristalina do mecanismo completo ancorado na realidade.",
  "detected_blind_spot": "Resumo de 3 a 6 palavras do ponto cego (ou vazio se a resposta foi excelente).",
  "detected_strength": "Resumo de 3 a 6 palavras do ponto forte demonstrado.",
  "recommend_stage": {profile['current_stage']}
}}
Regra para recommend_stage: mantenha {profile['current_stage']} normalmente; só aumente em +1 (máx 5) se a resposta demonstrar domínio consistente e rigoroso acima do estágio atual."""

    raw_text, used_model = call_gemini(prompt, use_search=False, expect_json=True, target_model="gemini-3.8-flash", max_attempts=2)
    res = extract_json_block(raw_text)

    score = float(res.get("score", 7.0))
    blind_spot = (res.get("detected_blind_spot") or "").strip()
    strength = (res.get("detected_strength") or "").strip()
    rec_stage = int(res.get("recommend_stage", profile["current_stage"]))
    rec_stage = max(1, min(5, rec_stage))

    blind_spots = list(profile["blind_spots"])
    strengths = list(profile["strengths"])
    if blind_spot and blind_spot not in blind_spots:
        blind_spots.append(blind_spot)
    if strength and strength not in strengths:
        strengths.append(strength)

    feedback_text = (
        f"**Pontos fortes:** {res.get('what_was_strong', '')}\n\n"
        f"**Peça que faltou:** {res.get('missing_piece', '')}\n\n"
        f"**Mecanismo completo:** {res.get('model_explanation', '')}"
    )

    db.save_inference_session(edition_id, category, date_str, difficulty, question, user_answer, feedback_text, score, blind_spot)
    db.update_cognitive_profile(rec_stage, STAGES[rec_stage], blind_spots, strengths)

    res["used_model"] = used_model
    res["new_stage"] = rec_stage
    res["new_stage_name"] = STAGES[rec_stage]
    return res


def ask_topic_deep_dive(topic_title, topic_context, user_question):
    prompt = f"""Você é o analista do Observatório Inteligente. Responda de forma direta, clara, sem enrolação e ancorada em fatos reais à dúvida do leitor sobre este tópico.

TÓPICO: {topic_title}
CONTEXTO DO RELATÓRIO:
{topic_context}

PERGUNTA DO LEITOR:
{user_question}

Responda em português brasileiro claro, explicando o mecanismo prático em 1 a 3 parágrafos objetivos."""
    text, used_model = call_gemini(prompt, use_search=True, expect_json=False, target_model="gemini-3.8-flash", max_attempts=2)
    return {"answer": text, "model": used_model}
