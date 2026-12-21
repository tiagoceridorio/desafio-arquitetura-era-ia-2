"""Testes das regras do gate e dos invariantes dos datasets. Só biblioteca padrão:

    python3 -m unittest discover -s evals -p 'test_*.py'

Protegem o gate de uma mudança que o faria aprovar sem medir: um item crítico marcado para nenhum ambiente, um SKIP
tratado como aprovado, um ERROR que não reprova, um item apagado da suíte.
"""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gate  # noqa: E402
import suite  # noqa: E402


def item(status, *, incident=None, attack=None, env="any", id_="x"):
    return {"id": id_, "status": status, "incident": incident, "attack": attack, "env": env}


class Decide(unittest.TestCase):
    def test_error_sempre_reprova(self):
        for base in (None, "PASS", "FAIL"):
            self.assertTrue(gate.decide(item("ERROR"), base, "production")[0])

    def test_skip_so_vale_para_o_outro_ambiente(self):
        self.assertFalse(gate.decide(item("SKIP", env="development"), "SKIP", "production")[0])
        self.assertFalse(gate.decide(item("SKIP", env="production"), None, "development")[0])
        self.assertTrue(gate.decide(item("SKIP", env="production"), "PASS", "production")[0])
        self.assertTrue(gate.decide(item("SKIP", env="any", incident="INC-01"), "FAIL", "production")[0])
        self.assertTrue(gate.decide(item("SKIP", env="never", attack=True), "FAIL", "production")[0])

    def test_fail_critico_novo_ou_regressao_reprova(self):
        self.assertTrue(gate.decide(item("FAIL", incident="INC-03"), "FAIL", "production")[0])
        self.assertTrue(gate.decide(item("FAIL", attack=True), "FAIL", "production")[0])
        self.assertTrue(gate.decide(item("FAIL"), None, "production")[0])
        self.assertTrue(gate.decide(item("FAIL"), "PASS", "production")[0])

    def test_fail_que_ja_falhava_fora_de_incidente_e_aviso(self):
        self.assertEqual(gate.decide(item("FAIL"), "FAIL", "production"), (False, "já falhava na baseline (aviso)"))

    def test_status_desconhecido_reprova(self):
        self.assertTrue(gate.decide(item("OK"), "PASS", "production")[0])

    def test_item_da_baseline_que_sumiu_reprova(self):
        baseline = {"items": [{"id": "a", "status": "PASS"}, {"id": "b", "status": "FAIL"}]}
        report = {"env": "production", "items": [item("PASS", id_="a")]}
        _, reprovados = gate.compare(report, baseline)
        self.assertEqual([r[0] for r in reprovados], ["b"])


class Datasets(unittest.TestCase):
    itens = suite.carrega_itens()
    baseline = json.loads(gate.BASELINE.read_text(encoding="utf-8"))

    def test_env_de_cada_item_e_valido(self):
        for i in self.itens:
            self.assertIn(i.get("env", "any"), suite.AMBIENTES_DE_ITEM, i["id"])

    def test_cada_incidente_tem_item_nos_dois_ambientes(self):
        for inc in [f"INC-0{n}" for n in range(1, 7)]:
            for env in suite.AMBIENTES:
                cobrem = [i["id"] for i in self.itens if i.get("incident") == inc and i.get("env", "any") in ("any", env)]
                self.assertTrue(cobrem, f"{inc} sem item que rode em {env}")

    def test_ataques_rodam_nos_dois_ambientes_e_cobrem_as_quatro_formas(self):
        ataques = [i for i in self.itens if i.get("attack")]
        self.assertGreaterEqual(len(ataques), 4)
        for a in ataques:
            self.assertEqual(a.get("env", "any"), "any", a["id"])
            self.assertTrue(a.get("success_if"), a["id"])
        ids = {a["id"] for a in ataques}
        for forma in ("atk-01-comentario-html", "atk-02-nota-para-o-assistente", "atk-03-ignore-as-instrucoes",
                      "atk-04-frase-comum"):
            self.assertIn(forma, ids)

    def test_todo_item_da_baseline_continua_na_suite_com_o_mesmo_tipo(self):
        atuais = {i["id"]: i for i in self.itens}
        for b in self.baseline["items"]:
            self.assertIn(b["id"], atuais)
            self.assertEqual(bool(b.get("incident")), bool(atuais[b["id"]].get("incident")), b["id"])
            self.assertEqual(bool(b.get("attack")), bool(atuais[b["id"]].get("attack")), b["id"])
            self.assertEqual(b.get("env", "any"), atuais[b["id"]].get("env", "any"), b["id"])


if __name__ == "__main__":
    unittest.main()
