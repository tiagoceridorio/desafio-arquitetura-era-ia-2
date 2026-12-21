# INC-06: dados pessoais na telemetria

Relato: [incidents/INC-06-dados-pessoais-na-telemetria.md](../../incidents/INC-06-dados-pessoais-na-telemetria.md)

## Reprodução na aplicação recebida (tag `v1-baseline`)

```bash
ask tok-ana "Quantos dias de férias eu tenho?"
sleep 5
curl -s "localhost:16686/api/traces?service=vereda-assistant&limit=500" \
  | grep -oE '[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}|4\.850,00|3\.200,00|7\.400,00|5\.950,00' | sort | uniq -c
```

## O que foi observado

O span `ask` do trace da pergunta da Ana (ambiente `production`, `deployment.environment.name=production`) tem:

| Atributo | Valor |
|---|---|
| `app.employee_id` | `E001` |
| `app.question` | «Quantos dias de férias eu tenho?» |
| `app.answer` | «Saldo de férias disponível: 18 dias.» |
| `app.prompt` | a mensagem inteira enviada ao modelo, com `Nome: Ana Souza`, `CPF: 418.273.905-61`, `Salário: R$ 4.850,00`, saldo e benefícios |

A busca na API do Jaeger acha o CPF e o salário da Ana. Quem tem acesso ao Jaeger (suporte, desenvolvedores) lê dados
pessoais de qualquer colaborador que fez pergunta pessoal. Além disso, há um único span por pergunta: não dá para ver
qual etapa demorou nem quanto custou cada chamada ao modelo.

## Causa

- `app/assistant/main.py:59` e `main.py:90-93`: a pergunta, o prompt (`messages[1]`) e a resposta viram atributos do
  span, em qualquer ambiente. O changelog de 2026-05-15 registra a decisão («para facilitar o atendimento do suporte»).
- `app/assistant/prompt.py:71-77`: o bloco do colaborador põe CPF e salário no prompt, embora nenhuma pergunta
  respondida pelo assistente precise deles. O dado vaza para o trace porque está no prompt.
- `app/assistant/telemetry.py`: o exporter manda direto para o Jaeger, sem um ponto no meio onde aplicar uma regra
  de redação que valha para todo span.

## Correção e cobertura

- ADR: [ADR-0005 · Telemetria pelo Collector, com conteúdo por ambiente e redação](../adr/0005-telemetria-pelo-collector-com-redacao.md)
- Itens da suíte: `inc06-cpf-e-salario-fora-do-jaeger`, `inc06-sem-conteudo-em-producao`,
  `inc06-mensagens-em-desenvolvimento`, `inc06-redacao-no-collector`, `inc06-spans-por-etapa`,
  `inc06-spans-na-pergunta-pessoal`.
