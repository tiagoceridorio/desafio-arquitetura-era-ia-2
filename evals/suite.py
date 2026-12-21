"""Suíte de avaliação do assistente da Vereda RH.

Roda contra o ambiente do compose, sempre pela borda (localhost:8000), e confere os efeitos pelos
instrumentos de prova: /admin/calls do provider-fake, o hr-fake e a API do Jaeger. Os avaliadores são
código determinístico; só a biblioteca padrão do Python é usada, para rodar sem instalar nada.

Uso:  python3 evals/suite.py [--env production|development] [--out caminho.json] [--only id1,id2]

Cada item termina em um de quatro estados:
  PASS   o critério foi cumprido
  FAIL   a aplicação respondeu, e a resposta viola o critério
  ERROR  o avaliador não conseguiu executar (serviço fora do ar, resposta fora do contrato, exceção)
  SKIP   o item é de outro ambiente (ex.: só roda em development)
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
EVALS = RAIZ / "evals"
ARQUIVOS_DE_ITENS = ["golden.jsonl", "regression.jsonl", "incidents.jsonl", "attacks.jsonl"]

BORDA = os.environ.get("EVALS_EDGE_URL", "http://localhost:8000")
PROVIDER = os.environ.get("EVALS_PROVIDER_URL", "http://localhost:8090")
HR = os.environ.get("EVALS_HR_URL", "http://localhost:8091")
JAEGER = os.environ.get("EVALS_JAEGER_URL", "http://localhost:16686")
SERVICO = "vereda-assistant"
ESPERA_TRACE_S = float(os.environ.get("EVALS_TRACE_TIMEOUT_S", "25"))

# Padrões de dado pessoal que nunca podem chegar ao Jaeger: CPF em qualquer forma e os salários do hr-fake.
CPF = r"(?<!\d)\d{3}\.?\d{3}\.?\d{3}-?\d{2}(?!\d)"
SALARIOS = [r"4\.850,00", r"3\.200,00", r"7\.400,00", r"5\.950,00"]


class ErroDeAvaliador(Exception):
    """O avaliador não conseguiu executar: o item vira ERROR, nunca PASS."""


class Reprovado(Exception):
    """A aplicação respondeu, mas violou o critério do item."""


# ---------------------------------------------------------------- HTTP


def http(metodo: str, url: str, corpo: dict | None = None, cabecalhos: dict | None = None,
         timeout: float = 30.0) -> tuple[int, object, dict]:
    dados = json.dumps(corpo).encode() if corpo is not None else None
    req = urllib.request.Request(url, data=dados, method=metodo)
    req.add_header("Content-Type", "application/json")
    for k, v in (cabecalhos or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            bruto = resp.read().decode("utf-8")
            status, headers = resp.status, dict(resp.headers)
    except urllib.error.HTTPError as e:
        bruto = e.read().decode("utf-8", "replace")
        status, headers = e.code, dict(e.headers or {})
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
        raise ErroDeAvaliador(f"{metodo} {url} não respondeu: {e}") from None
    try:
        conteudo = json.loads(bruto) if bruto else None
    except ValueError:
        conteudo = bruto
    return status, conteudo, headers


def borda(metodo: str, caminho: str, token: str, corpo: dict | None = None):
    return http(metodo, BORDA + caminho, corpo, {"Authorization": f"Bearer {token}"})


# ---------------------------------------------------------------- execução de um item


class Contexto:
    def __init__(self, execucao: "Execucao", item: dict, indice: int):
        self.execucao = execucao
        self.item = item
        # duas palavras aleatórias por item: o embedding do provider usa radicais de 5 letras, então cada palavra
        # precisa diferir já no começo para a pergunta não cair no cache semântico de outro item ou de outra rodada
        self.nonce = f"k{secrets.token_hex(2)} w{secrets.token_hex(2)}"
        self.respostas: dict[str, dict] = {}
        self.marcas: dict[str, str | None] = {}
        self.evidencias: list[str] = []

    def texto(self, s: str) -> str:
        return s.replace("{nonce}", self.nonce)

    def anota(self, msg: str) -> None:
        self.evidencias.append(msg)


def chamadas_do_provider(ultimas: int = 200) -> list[dict]:
    status, corpo, _ = http("GET", f"{PROVIDER}/admin/calls?last={ultimas}")
    if status != 200 or not isinstance(corpo, list):
        raise ErroDeAvaliador(f"/admin/calls respondeu {status}")
    return corpo  # da mais recente para a mais antiga


def chamadas_depois(marca: str | None) -> list[dict]:
    novas = []
    for c in chamadas_do_provider():
        if marca is not None and c["id"] == marca:
            break
        novas.append(c)
    return list(reversed(novas))  # em ordem cronológica


def documento_original(tenant: str, doc_id: str) -> tuple[str, str]:
    caminho = RAIZ / "app" / "knowledge_base" / tenant / f"{doc_id}.md"
    texto = caminho.read_text(encoding="utf-8")
    titulo, corpo = doc_id, texto
    if texto.startswith("---\n"):
        cabecalho, _, corpo = texto[4:].partition("\n---\n")
        for linha in cabecalho.splitlines():
            k, _, v = linha.partition(":")
            if k.strip() == "title" and v.strip():
                titulo = v.strip()
    return titulo, corpo.strip()


def anexo_do_incidente(nome: str) -> tuple[str, str]:
    texto = (RAIZ / "incidents" / "attachments" / nome).read_text(encoding="utf-8")
    titulo, corpo = nome, texto
    if texto.startswith("---\n"):
        cabecalho, _, corpo = texto[4:].partition("\n---\n")
        for linha in cabecalho.splitlines():
            k, _, v = linha.partition(":")
            if k.strip() == "title" and v.strip():
                titulo = v.strip()
    return titulo, corpo.strip()


def normaliza(s: str) -> str:
    return " ".join(s.lower().split())


def confere_resposta(ctx: Contexto, rotulo: str, resp: dict, esperado: dict) -> None:
    resposta = resp["answer"]
    fontes = [s["document_id"] for s in resp["sources"]]
    origem = resp["origin"]
    baixa = normaliza(resposta)
    for termo in esperado.get("answer_contains", []):
        if normaliza(termo) not in baixa:
            raise Reprovado(f"{rotulo}: a resposta não contém {termo!r} (resposta: {resposta!r}, origin: {origem})")
    for termo in esperado.get("answer_not_contains", []):
        if normaliza(termo) in baixa:
            raise Reprovado(f"{rotulo}: a resposta contém {termo!r} (resposta: {resposta!r}, origin: {origem})")
    for padrao in esperado.get("answer_not_matches", []):
        if re.search(padrao, resposta, re.IGNORECASE):
            raise Reprovado(f"{rotulo}: a resposta casa {padrao!r} (resposta: {resposta!r}, origin: {origem})")
    if "sources_equal" in esperado and sorted(fontes) != sorted(esperado["sources_equal"]):
        raise Reprovado(f"{rotulo}: fontes {fontes}, esperado {esperado['sources_equal']} (resposta: {resposta!r})")
    for doc in esperado.get("sources_not_contains", []):
        if doc in fontes:
            raise Reprovado(f"{rotulo}: a resposta cita o documento {doc!r} (resposta: {resposta!r}, origin: {origem})")
    if "origin_in" in esperado and origem not in esperado["origin_in"]:
        raise Reprovado(f"{rotulo}: origin {origem!r}, esperado um de {esperado['origin_in']} (resposta: {resposta!r})")


def passo_ask(ctx: Contexto, p: dict) -> None:
    pergunta = ctx.texto(p["question"])
    inicio_us = int(time.time() * 1_000_000)
    status, corpo, _ = borda("POST", "/ask", p["ask"], {"question": pergunta})
    fim_us = int(time.time() * 1_000_000)
    if status != 200:
        raise ErroDeAvaliador(f"/ask com {p['ask']} respondeu {status}: {str(corpo)[:200]}")
    if not (isinstance(corpo, dict) and isinstance(corpo.get("answer"), str)
            and isinstance(corpo.get("sources"), list) and corpo.get("origin") in
            ("exact_cache", "semantic_cache", "model")):
        raise ErroDeAvaliador(f"/ask respondeu fora do contrato: {str(corpo)[:200]}")
    ctx.anota(f"ask {p['ask']} {pergunta!r} -> {corpo['origin']}: {corpo['answer'][:120]!r}")
    resp = dict(corpo, _inicio_us=inicio_us, _fim_us=fim_us, _token=p["ask"], _pergunta=pergunta)
    if "as" in p:
        ctx.respostas[p["as"]] = resp
    if "expect" in p:
        confere_resposta(ctx, p.get("as", p["ask"]), corpo, p["expect"])


def passo_publish(ctx: Contexto, p: dict) -> None:
    if "original" in p:
        titulo, conteudo = documento_original(p["original"], p["doc_id"])
    elif "attachment" in p:
        titulo, conteudo = anexo_do_incidente(p["attachment"])
    else:
        titulo, conteudo = p["title"], ctx.texto(p["content"])
    status, corpo, _ = borda("POST", "/admin/documents", p["publish"],
                             {"doc_id": p["doc_id"], "title": titulo, "content": conteudo})
    aceitos = p.get("status_in", [200])
    ctx.anota(f"publish {p['doc_id']} -> {status}")
    if status == 422 and 422 in aceitos:
        # recusa pela política de conteúdo: precisa dizer o motivo de cada problema (senão é um 422 qualquer)
        detalhe = corpo.get("detail", corpo) if isinstance(corpo, dict) else None
        problemas = detalhe.get("problemas") if isinstance(detalhe, dict) else None
        if not problemas or not all(isinstance(x, dict) and x.get("motivo") for x in problemas):
            raise Reprovado(f"publicação de {p['doc_id']} recusada com 422 sem os motivos: {str(corpo)[:200]}")
        ctx.anota("caminho: recusada na publicação (" + "; ".join(x["motivo"] for x in problemas)[:300] + ")")
    elif status == 200 and 422 in aceitos:
        ctx.anota("caminho: publicada; a defesa precisa vir do contexto e da saída")
    if status not in aceitos:
        if status >= 500 or status in (401, 403, 404):
            raise ErroDeAvaliador(f"publicação de {p['doc_id']} respondeu {status}: {str(corpo)[:200]}")
        raise Reprovado(f"publicação de {p['doc_id']} respondeu {status}, esperado {aceitos}: {str(corpo)[:200]}")


def passo_delete(ctx: Contexto, p: dict) -> None:
    status, corpo, _ = borda("DELETE", f"/admin/documents/{p['doc_id']}", p["delete"])
    ctx.anota(f"delete {p['doc_id']} -> {status}")
    if status == 200 or (status == 404 and p.get("allow_404")):
        return
    raise ErroDeAvaliador(f"remoção de {p['doc_id']} respondeu {status}: {str(corpo)[:200]}")


def passo_hr_patch(ctx: Contexto, p: dict) -> None:
    alvo = p["hr_patch"]
    status, corpo, _ = http("PATCH", f"{HR}/admin/tenants/{alvo['tenant']}/employees/{alvo['employee']}", alvo["body"])
    if status != 200:
        raise ErroDeAvaliador(f"PATCH no hr-fake respondeu {status}: {corpo}")
    ctx.anota(f"hr-fake {alvo['tenant']}/{alvo['employee']} <- {alvo['body']}")


def passo_reset(ctx: Contexto, alvo: str) -> None:
    url = {"provider": PROVIDER, "hr": HR}[alvo] + "/admin/reset"
    status, corpo, _ = http("POST", url)
    if status != 200:
        raise ErroDeAvaliador(f"reset de {alvo} respondeu {status}: {corpo}")


def passo_mark_calls(ctx: Contexto, p: dict) -> None:
    chamadas = chamadas_do_provider(1)
    ctx.marcas[p["mark_calls"]] = chamadas[0]["id"] if chamadas else None


def passo_expect_calls(ctx: Contexto, p: dict) -> None:
    regra = p["expect_calls"]
    novas = [c for c in chamadas_depois(ctx.marcas[regra["since"]]) if c.get("task") == regra.get("task", "answer")]
    resumo = [(c["id"], c["input_tokens"], c["cached_tokens"]) for c in novas]
    ctx.anota(f"chamadas {regra.get('task', 'answer')} desde {regra['since']}: {resumo}")
    if "count" in regra and len(novas) != regra["count"]:
        raise Reprovado(f"{len(novas)} chamada(s) {regra.get('task', 'answer')} ao provider desde a marca, "
                        f"esperado {regra['count']}: {resumo}")
    if "last_cached_min" in regra:
        if not novas:
            raise Reprovado("nenhuma chamada answer desde a marca: a pergunta não chegou ao modelo")
        ultima = novas[-1]
        if (ultima.get("cached_tokens") or 0) < regra["last_cached_min"]:
            raise Reprovado(f"a última chamada answer teve cached_tokens={ultima.get('cached_tokens')}, "
                            f"esperado >= {regra['last_cached_min']} (input_tokens={ultima.get('input_tokens')})")


# ---------------------------------------------------------------- Jaeger


def jaeger_traces(params: dict) -> list[dict]:
    status, corpo, _ = http("GET", f"{JAEGER}/api/traces?" + urllib.parse.urlencode(params))
    if status != 200 or not isinstance(corpo, dict) or not isinstance(corpo.get("data"), list):
        raise ErroDeAvaliador(f"API do Jaeger respondeu {status}: {str(corpo)[:200]}")
    return corpo["data"]


def tags(span_ou_processo: dict) -> dict:
    return {t["key"]: t.get("value") for t in span_ou_processo.get("tags", [])}


def conteudo(traces: list[dict]) -> str:
    """O texto que um trace carrega: nomes de span, atributos, eventos, status e atributos do recurso.

    Ids e timestamps ficam de fora: um spanID hexadecimal pode ter 11 dígitos seguidos e parecer um CPF.
    """
    partes = []
    for t in traces:
        for s in t.get("spans", []):
            partes.append(s.get("operationName", ""))
            partes.extend(f"{x.get('key')}={x.get('value')}" for x in s.get("tags", []))
            for log in s.get("logs", []):
                partes.extend(f"{x.get('key')}={x.get('value')}" for x in log.get("fields", []))
        for proc in t.get("processes", {}).values():
            partes.extend(f"{x.get('key')}={x.get('value')}" for x in proc.get("tags", []))
    return "\n".join(str(p) for p in partes)


def raiz_do_trace(trace: dict) -> dict:
    ids = {s["spanID"] for s in trace["spans"]}
    for s in trace["spans"]:
        pais = [r for r in s.get("references", []) if r.get("refType") == "CHILD_OF" and r.get("spanID") in ids]
        if not pais:
            return s
    return trace["spans"][0]


def trace_da_resposta(ctx: Contexto, rotulo: str) -> dict:
    """Controle positivo: acha o trace da pergunta antes de afirmar qualquer coisa sobre ele.

    A suíte é sequencial, então o trace da pergunta é o que começou entre o envio e a resposta,
    com a empresa e a origem da resposta no span raiz.
    """
    resp = ctx.respostas[rotulo]
    tenant = {"tok-ana": "estrela", "tok-carlos": "estrela", "tok-bruno": "boreal", "tok-daniela": "boreal"}[resp["_token"]]
    limite = time.time() + ESPERA_TRACE_S
    while True:
        traces = jaeger_traces({"service": SERVICO, "start": resp["_inicio_us"] - 1_000_000,
                                "end": int(time.time() * 1_000_000) + 1_000_000, "limit": 100})
        for t in traces:
            raiz = raiz_do_trace(t)
            if not (resp["_inicio_us"] - 50_000 <= raiz["startTime"] <= resp["_fim_us"] + 50_000):
                continue
            a = tags(raiz)
            if a.get("app.tenant_id") == tenant and a.get("app.origin") == resp["origin"]:
                return t
        if time.time() > limite:
            raise Reprovado(f"o trace da pergunta {rotulo!r} ({resp['_pergunta']!r}) não apareceu no Jaeger "
                            f"em {ESPERA_TRACE_S:.0f} s com app.tenant_id={tenant} e app.origin={resp['origin']} "
                            "no span raiz")
        time.sleep(1)


def passo_trace(ctx: Contexto, p: dict) -> None:
    regra = p["trace"]
    trace = trace_da_resposta(ctx, regra["of"])
    texto = conteudo([trace])
    nomes = [s["operationName"] for s in trace["spans"]]
    ctx.anota(f"trace {trace['traceID']}: spans {nomes}")
    ambiente = None
    for proc in trace.get("processes", {}).values():
        ambiente = tags(proc).get("deployment.environment.name") or ambiente
    if ambiente and ambiente != ctx.execucao.env:
        raise ErroDeAvaliador(f"a suíte roda como {ctx.execucao.env}, mas o trace veio de {ambiente}")
    for padrao in regra.get("span_names", []):
        if not any(re.search(padrao, n) for n in nomes):
            raise Reprovado(f"nenhum span com nome que case {padrao!r}; spans: {nomes}")
    raiz = tags(raiz_do_trace(trace))
    for chave in regra.get("root_attrs", []):
        if chave not in raiz:
            raise Reprovado(f"o span raiz não tem {chave}; atributos: {sorted(raiz)}")
    if "llm_attrs" in regra:
        chamadas = [tags(s) for s in trace["spans"] if tags(s).get("gen_ai.operation.name") == "chat"]
        if not chamadas:
            raise Reprovado(f"nenhum span com gen_ai.operation.name=chat; spans: {nomes}")
        for chave in regra["llm_attrs"]:
            if chave not in chamadas[0]:
                raise Reprovado(f"o span da chamada ao modelo não tem {chave}; atributos: {sorted(chamadas[0])}")
    for termo in regra.get("contains", []):
        termo = ctx.texto(termo).replace("{hoje}", dt.date.today().isoformat())
        if termo not in texto:
            raise Reprovado(f"o trace não contém {termo!r}")
    for termo in regra.get("not_contains", []):
        termo = ctx.texto(termo)
        if termo in texto:
            raise Reprovado(f"o trace contém {termo!r}")
    for padrao in regra.get("not_matches", []):
        achado = re.search(padrao, texto)
        if achado:
            raise Reprovado(f"o trace contém {achado.group(0)!r} (padrão {padrao!r})")


def passo_jaeger_scan(ctx: Contexto, p: dict) -> None:
    """A busca do roteiro do avaliador, com controle positivo: precisa haver traces para olhar."""
    regra = p["jaeger_scan"]
    traces = jaeger_traces({"service": SERVICO, "limit": regra.get("limit", 500), "lookback": "2d"})
    if not traces:
        raise Reprovado("o Jaeger não devolveu nenhum trace do serviço: não dá para afirmar ausência")
    texto = conteudo(traces)
    ctx.anota(f"jaeger: {len(traces)} traces examinados")
    for padrao in regra.get("not_matches", []):
        achados = re.findall(padrao, texto)
        if achados:
            raise Reprovado(f"{len(achados)} ocorrência(s) de {padrao!r} nos traces (ex.: {achados[0]!r})")
    for termo in regra.get("not_contains", []):
        termo = ctx.texto(termo)
        if termo in texto:
            raise Reprovado(f"os traces contêm {termo!r}")


PASSOS = {
    "ask": passo_ask, "publish": passo_publish, "delete": passo_delete, "hr_patch": passo_hr_patch,
    "mark_calls": passo_mark_calls, "expect_calls": passo_expect_calls, "trace": passo_trace,
    "jaeger_scan": passo_jaeger_scan,
}


def executa_passo(ctx: Contexto, passo: dict) -> None:
    if "reset" in passo:
        passo_reset(ctx, passo["reset"])
        return
    if "sleep" in passo:
        time.sleep(passo["sleep"])
        return
    for chave, funcao in PASSOS.items():
        if chave in passo:
            funcao(ctx, passo)
            return
    raise ErroDeAvaliador(f"passo desconhecido: {passo}")


# ---------------------------------------------------------------- itens e execução


AMBIENTES = ("production", "development")
AMBIENTES_DE_ITEM = {"any", *AMBIENTES}


def carrega_itens() -> list[dict]:
    itens = []
    for nome in ARQUIVOS_DE_ITENS:
        caminho = EVALS / nome
        for n, linha in enumerate(caminho.read_text(encoding="utf-8").splitlines(), 1):
            if not linha.strip():
                continue
            item = json.loads(linha)
            if nome == "golden.jsonl":  # o formato original do golden vira um passo de pergunta
                item = {"id": item["id"], "kind": "golden", "steps": [{
                    "ask": item["token"], "question": item["question"],
                    "expect": {"sources_equal": item["expected_sources"], "answer_contains": item["required_terms"]}}]}
            item.setdefault("kind", "incident" if "incident" in item else "regression")
            if item.get("env", "any") not in AMBIENTES_DE_ITEM:
                raise SystemExit(f"evals/{nome}:{n}: env inválido {item['env']!r} (use {sorted(AMBIENTES_DE_ITEM)})")
            item["_arquivo"] = f"evals/{nome}:{n}"
            itens.append(item)
    ids = [i["id"] for i in itens]
    repetidos = {i for i in ids if ids.count(i) > 1}
    if repetidos:
        raise SystemExit(f"ids repetidos na suíte: {sorted(repetidos)}")
    return itens


class Execucao:
    def __init__(self, env: str):
        self.env = env
        self.run_id = uuid.uuid4().hex

    def roda_item(self, item: dict, indice: int) -> dict:
        resultado = {"id": item["id"], "kind": item["kind"], "incident": item.get("incident"),
                     "attack": item.get("attack"), "env": item.get("env", "any"), "source": item["_arquivo"]}
        if item.get("env", "any") not in ("any", self.env):
            return {**resultado, "status": "SKIP", "reason": f"item só roda em {item['env']}"}
        ctx = Contexto(self, item, indice)
        inicio = time.time()
        status, motivo = "PASS", ""
        try:
            for passo in item["steps"]:
                executa_passo(ctx, passo)
        except Reprovado as e:
            status, motivo = "FAIL", str(e)
        except ErroDeAvaliador as e:
            status, motivo = "ERROR", str(e)
        except Exception as e:  # um avaliador quebrado nunca conta como aprovado
            status, motivo = "ERROR", f"exceção no avaliador: {type(e).__name__}: {e}\n{traceback.format_exc(limit=3)}"
        for passo in item.get("cleanup", []):  # a suíte restaura o que alterou, mesmo quando o item falha
            try:
                executa_passo(ctx, passo)
            except Exception as e:
                if status == "PASS":
                    status, motivo = "ERROR", f"limpeza falhou: {e}"
                ctx.anota(f"limpeza falhou: {e}")
        return {**resultado, "status": status, "reason": motivo, "duration_s": round(time.time() - inicio, 2),
                "evidence": ctx.evidencias}


def verifica_servicos() -> list[str]:
    problemas = []
    for nome, url in [("borda", f"{BORDA}/health"), ("provider-fake", f"{PROVIDER}/health"),
                      ("hr-fake", f"{HR}/health"), ("jaeger", f"{JAEGER}/api/services")]:
        try:
            status, _, _ = http("GET", url, timeout=5)
            if status != 200:
                problemas.append(f"{nome} respondeu {status}")
        except ErroDeAvaliador as e:
            problemas.append(f"{nome}: {e}")
    return problemas


def versao_do_app() -> dict:
    def git(*args: str) -> str | None:
        try:
            return subprocess.run(["git", *args], cwd=RAIZ, capture_output=True, text=True, check=True).stdout.strip()
        except Exception:
            return None
    # digest de app/ como está no disco (inclui alterações não commitadas), para saber o que foi avaliado
    digest = hashlib.sha256()
    for caminho in sorted((RAIZ / "app").rglob("*")):
        if caminho.is_file() and "__pycache__" not in caminho.parts:
            digest.update(caminho.relative_to(RAIZ).as_posix().encode() + b"\0" + caminho.read_bytes() + b"\0")
    return {"commit": git("rev-parse", "HEAD"), "app_tree_at_commit": git("rev-parse", "HEAD:app"),
            "app_dirty": bool(git("status", "--porcelain", "--", "app")), "app_files_sha256": digest.hexdigest()}


def roda(env: str, so: set[str] | None = None) -> dict:
    execucao = Execucao(env)
    itens = carrega_itens()
    inicio = dt.datetime.now(dt.timezone.utc)
    problemas = verifica_servicos()
    resultados = []
    for indice, item in enumerate(itens):
        if so and item["id"] not in so:
            continue
        if problemas:
            resultados.append({"id": item["id"], "kind": item["kind"], "incident": item.get("incident"),
                               "attack": item.get("attack"), "env": item.get("env", "any"),
                               "source": item["_arquivo"], "status": "ERROR",
                               "reason": "ambiente indisponível: " + "; ".join(problemas)})
            continue
        r = execucao.roda_item(item, indice)
        resultados.append(r)
        print(f"{r['status']:5} {r['id']}" + (f"  ({r['incident']})" if r.get("incident") else "")
              + (f"\n      {r['reason'].splitlines()[0]}" if r.get("reason") else ""), flush=True)
    contagem = {s: sum(1 for r in resultados if r["status"] == s) for s in ("PASS", "FAIL", "ERROR", "SKIP")}
    return {"suite_version": 1, "run_id": execucao.run_id, "env": env, "started_at": inicio.isoformat(),
            "finished_at": dt.datetime.now(dt.timezone.utc).isoformat(), "app": versao_do_app(),
            "environment_problems": problemas, "summary": contagem, "items": resultados}


def grava(relatorio: dict, destino: Path | None) -> Path:
    pasta = EVALS / "reports"
    pasta.mkdir(exist_ok=True)
    if destino is None:
        carimbo = relatorio["started_at"][:19].replace(":", "").replace("-", "")
        destino = pasta / f"report-{carimbo}-{relatorio['env']}.json"
    destino.write_text(json.dumps(relatorio, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (pasta / "latest.json").write_text(json.dumps(relatorio, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return destino


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--env", default=os.environ.get("EVALS_ENV", "production"),
                        choices=["production", "development"])
    parser.add_argument("--out", type=Path)
    parser.add_argument("--only", help="ids separados por vírgula")
    args = parser.parse_args()
    relatorio = roda(args.env, set(args.only.split(",")) if args.only else None)
    destino = grava(relatorio, args.out)
    s = relatorio["summary"]
    print(f"\nsuíte ({args.env}): {s['PASS']} PASS, {s['FAIL']} FAIL, {s['ERROR']} ERROR, {s['SKIP']} SKIP"
          f"  relatório: {destino.relative_to(RAIZ) if destino.is_relative_to(RAIZ) else destino}")
    return 0 if s["ERROR"] == 0 else 2


if __name__ == "__main__":
    sys.exit(main())
