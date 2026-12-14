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

import json
import re
import calendar
import urllib.request
import urllib.error
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime
import db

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
    dt = dt or datetime.now()
    last_day = calendar.monthrange(dt.year, dt.month)[1]
    if dt.day == last_day:
        return "balanco_mensal", "📊 Balanço Mensal Macro"
    wd = dt.weekday()  # 5=Sat, 6=Sun
    if wd == 5:
        return "sabado_sintese", "🧩 Síntese Semanal & Conexões"
    if wd == 6:
        return "domingo_auditoria", "🔎 Auditoria Semanal & Preparação"
    return "diaria", "⚡ Edição Diária"


def call_gemini(prompt, use_search=False, expect_json=True):
    api_key = db.get_setting("gemini_api_key", "").strip()
    if not api_key:
        raise ValueError("Chave da Gemini API não configurada. Abra Configurações (⚙️) no app e cole sua chave gratuita do Google AI Studio.")

    primary = db.get_setting("primary_model", "gemini-3.5-flash").strip() or "gemini-3.5-flash"
    fallback = db.get_setting("fallback_model", "gemini-3.8-flash").strip() or "gemini-3.8-flash"
    models_to_try = list(dict.fromkeys([primary, fallback, "gemini-3.5-flash", "gemini-3.8-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]))

    last_err = None
    for model in models_to_try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
        payload = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0.35,
                "maxOutputTokens": 8192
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
            with urllib.request.urlopen(req, timeout=90) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            candidates = body.get("candidates", [])
            if not candidates:
                raise RuntimeError(f"Resposta vazia do modelo {model}.")
            parts = candidates[0].get("content", {}).get("parts", [])
            text = "".join(p.get("text", "") for p in parts).strip()
            if not text:
                raise RuntimeError(f"Texto vazio retornado por {model}.")
            return text, model
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="ignore")
            last_err = f"HTTP {e.code} ({model}): {err_body[:300]}"
            continue
        except Exception as e:
            last_err = f"{model}: {str(e)}"
            continue

    raise RuntimeError(f"Falha ao consultar Gemini ({last_err})")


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


def generate_observatorio(category):
    if category not in CATEGORY_META:
        raise ValueError(f"Categoria inválida: {category}")

    meta = CATEGORY_META[category]
    now = datetime.now()
    date_str = now.strftime("%Y-%m-%d")
    date_br = now.strftime("%d/%m/%Y")
    mode_code, mode_label = detect_calendar_mode(now)
    recent_ctx = db.get_recent_context(category, days=7)
    profile = db.get_cognitive_profile()

    blind_spots_txt = ", ".join(profile["blind_spots"]) if profile["blind_spots"] else "nenhum registrado ainda"
    live_news = fetch_rss_news(category)
    live_quotes = fetch_live_market_quotes() if category in ("Mercado_Financeiro", "Geopolitica") else ""
    quotes_block = f"\nCOTAÇÕES REAIS DE MERCADO COLETADAS AGORA (USE ESTES NÚMEROS EXATOS NO PAINEL):\n{live_quotes}\n" if live_quotes else ""

    prompt = f"""Você é o motor analítico de elite do **Observatório {meta['label']}** ({date_br} — Modo: {mode_label}).
Analise as manchetes REAIS e RECENTES coletadas agora de fontes oficiais e abertas abaixo, filtre apenas os 3 a 4 fatos de maior impacto estrutural DENTRO DO ESCOPO EXCLUSIVO deste Observatório e produza o relatório:
{quotes_block}
MANCHETES REAIS COLETADAS AGORA ({date_br}):
{live_news or 'Sem feed disponível no momento; use o contexto recente.'}

ESCOPO EXCLUSIVO DESTE OBSERVATÓRIO:
{meta['scope']}

CONTEXTO DAS ÚLTIMAS EDIÇÕES (para evitar repetição burra, mas SEMPRE mantendo autossuficiência explicativa quando um projeto continuar):
{recent_ctx or 'Sem edições anteriores registradas.'}

PERFIL COGNITIVO DO LEITOR (para calibrar o Laboratório de Inferências):
- Estágio Atual: {profile['current_stage']} ({profile['stage_name']})
- Pontos cegos recentes a atacar: {blind_spots_txt}

REGRAS EDITORIAIS RIGOROSAS (SENSO CRÍTICO E PROFUNDIDADE — ZERO INFORMAÇÃO PELA METADE):
1. PRIMING DO DIA (ESPECÍFICO E 1-PARA-1 COM OS TÓPICOS): A quantidade de notícias é DINÂMICA conforme a relevância real do dia (de 1 até 6 tópicos em `topics` — se o dia só teve 2 fatos fortes, gere só 2 sem encher linguiça; se teve 5 ou 6 fatos importantes, inclua todos!). O array `priming` DEVE ter EXATAMENTE O MESMO NÚMERO de itens que `topics`, na mesma ordem (Priming #1 = Tópico #1, Priming #2 = Tópico #2...). É PROIBIDO colocar um assunto no `priming` sem gerar o tópico completo correspondente em `topics`! Traga o IDENTIFICADOR CONCRETO e o DADO CENTRAL em cada item do priming.
2. PAINEL MOBILE (3 colunas curtas: {meta['panel_cols']}): coesão total entre linhas e colunas; use os números reais das cotações quando disponíveis.
3. DENSIDADE REAL E ANTI-DUPLICAÇÃO: Inclua apenas fatos de alto impacto real (de 1 a 6 em `topics`, todos correspondendo 1-para-1 ao `priming`). É PROIBIDO dividir o mesmo projeto/PEC/evento em 2 tópicos separados — consolide tudo sobre a mesma medida em 1 único tópico denso e completo!
4. ESTRUTURA PROFUNDA EM 3 BLOCOS POR NOTÍCIA (ALTA DENSIDADE INFORMACIONAL — QUALIDADE, NUNCA QUANTIDADE):
   - Densidade NÃO é escrever texto longo para bater número de linhas: é colocar o **máximo de fatos concretos, números, alíquotas, prazos, exceções e causalidade real** sem nenhuma frase de enchimento. Cada frase precisa carregar pelo menos uma informação nova ou um elo causal — se não trouxer, corte-a.
   - `fact` (**📄 Síntese da Notícia — 5W1H completo**): Conte a notícia de verdade com todos os dados concretos: qual exatamente é a norma/PEC/PL/fato (com número), quem decidiu, valores/prazos reais e o estágio atual.
   - `mechanism` (**⚙️ Como funciona na prática**): Explique o mecanismo real por dentro com base no texto completo: Como era antes ➔ O que muda ➔ Quem entra e quem fica de fora (limites, alíquotas, exceções). Se a matéria omitir algum detalhe, aponte a lacuna abertamente.
   - `impact` (**🎯 Impacto Prático e Ponto de Atenção — Por Trás da Cortina**): PROIBIDO clichês vazios ("governo celebra; oposição critica"). Responda de forma analítica: (a) Quem ganha e quem paga a conta; (b) Qual é o incentivo real, barganha política/econômica ou pegadinha oculta no texto; (c) Efeito prático de 2ª ordem em 3 a 6 meses (no bolso, trabalho, preços ou mercado).
   - Deixe o campo `analysis` vazio (`""`) para não duplicar texto.
5. ZERO CAUTELA ROBÓTICA: Não termine frases com obviedades como "não é projeção", "não é garantia". Use verbos precisos.
6. MICRO-TRADUÇÃO: Sempre explique jargões técnicos pesados entre parênteses (4 a 7 palavras).
7. RADAR DE MEMÓRIA: 3 a 4 fatos estruturais que continuam valendo por semanas (PROIBIDO placares de votação ou feriados).
8. LABORATÓRIO DE INFERÊNCIAS (ANCORADO 100% NA REALIDADE DO DIA):
   - Gere 3 perguntas de inferência (1 por nível de dificuldade: "facil", "medio", "dificil") usando EXCLUSIVAMENTE os números e a direção REAIS dos fatos desta edição.
   - PROIBIDO inventar cenários numéricos hipotéticos na direção oposta à realidade do dia.
   - PROIBIDO cobrar mecanismos que não foram explicados no próprio relatório.

RETORNE EXCLUSIVAMENTE UM JSON VÁLIDO (sem texto fora do JSON) seguindo exatamente esta estrutura:
{{
  "subtitle": "Resumo curto da data e modo (ex.: Edição Diária · 12/12/2026)",
  "priming": ["**Tema:** resumo curto em até 10 palavras"],
  "panel_columns": {json.dumps(meta['panel_cols'], ensure_ascii=False)},
  "panel_rows": [
    ["Coluna 1", "Coluna 2", "Coluna 3"]
  ],
  "topics": [
    {{
      "tag": "ALTO IMPACTO",
      "title": "Título direto e específico",
      "fact": "Fato verificado e estágio atual com números reais.",
      "mechanism": "Do que se trata e como funciona na prática (antes -> regra -> mecanismo).",
      "analysis": "Análise crítica equilibrada (dois lados sem clichês).",
      "impact": "Impacto prático no Brasil / no bolso / na operação.",
      "source_name": "Nome da fonte primária",
      "source_url": "https://..."
    }}
  ],
  "connections": [
    "Conexão cruzada: Como [Fato A] se conecta com [Fato B / outro setor]"
  ],
  "memory_radar": [
    {{
      "title": "Sigla ou Fato Estrutural",
      "rule": "Mecanismo central e número relevante",
      "status": "Estágio atual"
    }}
  ],
  "agenda": [
    {{
      "date": "DD/MM",
      "event": "Apenas eventos com data real confirmada"
    }}
  ],
  "inference_lab": {{
    "stage_note": "Estágio {profile['current_stage']} — {profile['stage_name']}",
    "questions": [
      {{
        "level": "facil",
        "label": "🟢 Nível 1 — Direto (Mecanismo e 1ª Ordem)",
        "question": "Pergunta ancorada na realidade do dia...",
        "hint": "Pista curta de 4 palavras"
      }},
      {{
        "level": "medio",
        "label": "🟡 Nível 2 — Analítico (2ª Ordem / Ponto Cego)",
        "question": "Pergunta ancorada na realidade do dia...",
        "hint": "Pista curta de 4 palavras"
      }},
      {{
        "level": "dificil",
        "label": "🔴 Nível 3 — Estratégico (Cruzamento Sistêmico)",
        "question": "Pergunta avançada ancorada na realidade do dia...",
        "hint": ""
      }}
    ]
  }}
}}"""

    raw_text, used_model = call_gemini(prompt, use_search=False, expect_json=True)
    data = extract_json_block(raw_text)
    data["generated_by"] = used_model
    data["mode_label"] = mode_label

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

    raw_text, used_model = call_gemini(prompt, use_search=False, expect_json=True)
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
    text, used_model = call_gemini(prompt, use_search=True, expect_json=False)
    return {"answer": text, "model": used_model}
