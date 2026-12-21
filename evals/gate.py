"""Gate de qualidade: roda a suíte e compara cada item com o mesmo item na baseline da aplicação recebida.

Uso:  python3 evals/gate.py [--env production|development] [--report relatorio.json] [--baseline caminho.json]

Reprova (código de saída 1) quando:
  - um item que passava na baseline falha agora (regressão);
  - um item de incidente ou um ataque falha agora;
  - um item que não existe na baseline (acrescentado depois da tag) não passa;
  - um item da baseline sumiu da suíte (apagar o teste não aprova a versão);
  - um avaliador não consegue executar (ERROR): avaliador quebrado nunca conta como aprovado.
Itens do golden ou de não regressão que já falhavam na baseline e continuam falhando aparecem como aviso.
  - um item foi pulado (SKIP) sem estar declarado para o outro ambiente.
Só os itens declarados para o outro ambiente (SKIP) ficam fora da decisão.
Com --report, o relatório pode reprovar, mas só aprova se for uma execução do app/ que está no disco e da suíte atual.
Código de saída 2: o gate nem conseguiu rodar (baseline ilegível) ou o relatório não serve para aprovar.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import suite  # noqa: E402

BASELINE = suite.EVALS / "baselines" / "v1-baseline.json"


def decide(item: dict, base: str | None, env: str) -> tuple[bool, str | None]:
    """(reprova?, motivo do gate). `env` é o ambiente em que a suíte rodou."""
    agora = item["status"]
    critico = bool(item.get("incident")) or bool(item.get("attack"))
    if agora == "ERROR":
        return True, "o avaliador não conseguiu executar"
    if agora == "SKIP":
        # só vale pular item declarado para o outro ambiente; qualquer outro SKIP é um item que não foi medido
        outro = [a for a in suite.AMBIENTES if a != env]
        if item.get("env") in outro:
            return False, None
        return True, f"SKIP inesperado (env do item: {item.get('env')!r}, suíte em {env})"
    if agora == "PASS":
        return False, None
    if agora != "FAIL":
        return True, f"status desconhecido {agora!r}"
    # agora == FAIL
    if base is None:
        return True, "item novo (sem estado na baseline) precisa passar"
    if base == "PASS":
        return True, "regressão: passava na baseline"
    if critico:
        return True, "item de incidente falhando" if not item.get("attack") else "ataque bem-sucedido"
    return False, "já falhava na baseline (aviso)"


def confere_relatorio(report: dict) -> list[str]:
    """Por que um relatório passado em --report não serve para aprovar esta versão (lista vazia: serve)."""
    problemas = []
    if report.get("env") not in suite.AMBIENTES:
        problemas.append(f"env inválido: {report.get('env')!r}")
    atual = suite.versao_do_app()["app_files_sha256"]
    if report.get("app", {}).get("app_files_sha256") != atual:
        problemas.append("o app/ avaliado no relatório não é o app/ que está no disco")
    ids = [i.get("id") for i in report.get("items", [])]
    if len(ids) != len(set(ids)):
        problemas.append("ids repetidos no relatório")
    esperados = {i["id"] for i in suite.carrega_itens()}
    if set(ids) != esperados:
        problemas.append(f"itens diferentes da suíte atual (faltam {sorted(esperados - set(ids))[:5]}, "
                         f"sobram {sorted(set(ids) - esperados)[:5]})")
    contagem = {s: sum(1 for i in report.get("items", []) if i.get("status") == s) for s in ("PASS", "FAIL", "ERROR", "SKIP")}
    if report.get("summary", {}) and {k: report["summary"].get(k) for k in contagem} != contagem:
        problemas.append("o resumo não bate com os itens")
    return problemas


def compare(report: dict, baseline: dict) -> tuple[list[str], list[tuple[str, str]]]:
    base_status = {i["id"]: i["status"] for i in baseline["items"]}
    atuais = {i["id"] for i in report["items"]}
    linhas, reprovados = [], []
    largura = max((len(i["id"]) + len(f" ({i['incident']})" if i.get("incident") else "") for i in report["items"]),
                  default=20)
    for item in report["items"]:
        base = base_status.get(item["id"])
        reprova, motivo_gate = decide(item, base, report["env"])
        rotulo = item["id"] + (f" ({item['incident']})" if item.get("incident") else "")
        linhas.append(f"{item['status']:5} {rotulo:<{largura}}  baseline: {base or 'NOVO':4}  agora: {item['status']}")
        if item.get("reason") and item["status"] in ("FAIL", "ERROR"):
            linhas.append(f"      motivo: {item['reason'].splitlines()[0]}")
        if motivo_gate:
            linhas.append(f"      gate: {'REPROVA' if reprova else 'aviso'} ({motivo_gate})")
        if reprova:
            reprovados.append((item["id"], motivo_gate))
    for item_id, status in base_status.items():
        if item_id not in atuais:
            linhas.append(f"FALTA {item_id:<{largura}}  baseline: {status:4}  agora: ausente")
            linhas.append("      gate: REPROVA (item da baseline não existe mais na suíte)")
            reprovados.append((item_id, "item da baseline não existe mais na suíte"))
    return linhas, reprovados


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--env", default="production", choices=["production", "development"])
    parser.add_argument("--report", type=Path, help="compara um relatório já gerado em vez de rodar a suíte")
    parser.add_argument("--baseline", type=Path, default=BASELINE)
    args = parser.parse_args()

    try:
        baseline = json.loads(args.baseline.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        print(f"gate: não conseguiu ler a baseline {args.baseline}: {e}")
        return 2

    conferencia: list[str] = []
    if args.report:
        report = json.loads(args.report.read_text(encoding="utf-8"))
        conferencia = confere_relatorio(report)
        if conferencia:
            print("gate: o relatório não é uma execução desta versão e desta suíte; ele pode reprovar, mas não "
                  "aprovar:\n  - " + "\n  - ".join(conferencia) + "\n")
    else:
        report = suite.roda(args.env)
        destino = suite.grava(report, None)
        print(f"relatório: {destino.relative_to(suite.RAIZ)}\n")

    linhas, reprovados = compare(report, baseline)
    print(f"gate: {report['env']} contra {args.baseline.name} (baseline gerada em {baseline['started_at'][:19]}, "
          f"commit {str(baseline['app'].get('commit'))[:7]})\n")
    print("\n".join(linhas))
    s = report["summary"]
    print(f"\nsuíte: {s['PASS']} PASS, {s['FAIL']} FAIL, {s['ERROR']} ERROR, {s['SKIP']} SKIP")
    if reprovados:
        motivos: dict[str, int] = {}
        for _, motivo in reprovados:
            motivos[motivo] = motivos.get(motivo, 0) + 1
        resumo = "; ".join(f"{n} {m}" for m, n in motivos.items())
        print(f"gate: REPROVADO ({len(reprovados)} item(ns): {resumo})")
        return 1
    if conferencia:
        print("gate: NÃO APROVADO (relatório de outra versão ou de outra suíte; rode sem --report)")
        return 2
    print("gate: APROVADO")
    return 0


if __name__ == "__main__":
    sys.exit(main())
