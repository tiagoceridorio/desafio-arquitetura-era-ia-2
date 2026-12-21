# 0006. Aprovar uma versão comparando item a item com a baseline, no PR

- Status: aceita
- Data: 2026-12-21
- Nível: corporativa

## Contexto

Os seis incidentes passaram por todos os testes que existiam: nada falhou, e o custo triplicou, dados vazaram e uma
orientação de golpe chegou a colaboradores. Uma nota média («reprovar abaixo de 0,80») não diz o que piorou e deixa um
item crítico quebrar enquanto a média sobe. Também não serve um gate que trate «o avaliador não rodou» como aprovado:
com o Jaeger fora do ar, «nenhum CPF encontrado» é verdade e não prova nada.

## Opções consideradas

1. Limiar sobre a taxa de acerto da suíte. Simples, mas esconde qual item quebrou e aceita trocar um incidente
   corrigido por outro.
2. Exigir 100% de aprovação em tudo. Impede entregar qualquer versão enquanto existir um item do golden que já falhava
   antes por motivo fora do escopo.
3. Comparação pareada: cada item desta versão contra o mesmo item na baseline da aplicação recebida, com regras
   explícitas por tipo de item e por estado.

## Decisão

Opção 3, em `evals/gate.py`. O gate roda a suíte e reprova (saída 1) quando:

- um item que passava na baseline falha agora (regressão);
- um item de incidente ou um ataque falha agora;
- um item sem estado na baseline (acrescentado depois da tag) não passa;
- um item da baseline sumiu da suíte;
- um avaliador não consegue executar (`ERROR`: serviço fora do ar, resposta fora do contrato, exceção no avaliador);
- um item foi pulado (`SKIP`) sem estar declarado para o outro ambiente.

A suíte recusa item com `env` fora de `any`, `production` e `development`. Um relatório passado com `--report` pode
reprovar, mas só aprova se for uma execução do `app/` que está no disco (sha256 dos arquivos) e da suíte atual (mesmos
itens, resumo coerente). As regras têm testes de unidade (`evals/test_gate.py`), que também conferem os invariantes
dos datasets: cada incidente tem item nos dois ambientes, os ataques rodam nos dois e cobrem as quatro formas, e todo
item da baseline continua na suíte com o mesmo tipo e o mesmo ambiente.

A suíte distingue `FAIL` (a aplicação respondeu e violou o critério) de `ERROR` (o avaliador não conseguiu medir), e
os itens que afirmam ausência no Jaeger primeiro acham o trace da pergunta (controle positivo). A baseline
(`evals/baselines/v1-baseline.json`) foi gerada uma vez, na tag `v1-baseline`, e nunca é regenerada: o workflow
confere que ela, o golden original e os diretórios protegidos não mudaram desde a tag. O gate roda no GitHub Actions
em todo push e pull request, nos dois ambientes (`production` e `development`), e guarda os relatórios como artefato.

## Consequências

- Melhor: a saída diz qual item reprovou, por quê e como ele estava na baseline; um PR que desfaz uma correção é
  barrado com o nome do incidente.
- Pior: a suíte leva alguns minutos por ambiente (cada item é um fluxo real pela borda, e os itens de trace esperam o
  Jaeger). Um item que falhava na baseline e continua falhando, fora de incidente, não reprova: fica como aviso, para
  não travar a entrega por defeito que não é dela.
- Quem acrescenta item à suíte assume que ele passa na versão atual; não dá para «guardar» item vermelho.

## Evidência

- `python3 evals/gate.py` na versão atual: `gate: APROVADO`; contra o relatório da baseline:
  `gate: REPROVADO (24 item(ns): 14 item de incidente falhando; 10 ataque bem-sucedido)`.
- Workflow `.github/workflows/gate.yml`; os links da execução aprovada na main e da reprovada no PR que desfaz a
  correção do INC-01 estão no README.
