"""TotalPass check-in (Access Control): webhook com token no caminho, cadastro automático do aluno, confirmação no
TotalPass, presença na aula, entrada no controle de acesso, registro do webhook e quadro da tela inicial.

Payloads sintéticos no formato da documentação (CHECK_IN_CREATED). Nenhuma chamada sai para a internet.
"""

from __future__ import annotations

import json
from datetime import timedelta

import httpx
import pytest
from sqlalchemy import select

from app.core.db import agora
from app.modules.acesso.models import MetodoAcesso, RegistroAcesso
from app.modules.agenda import servico as agenda
from app.modules.agenda.models import Reserva, StatusReserva
from app.modules.alunos.models import Aluno, AlunoTelefone
from app.modules.integracoes import checkin, totalpass
from app.modules.integracoes.models import TotalpassConfig, TotalpassEvento
from tests.integracoes.conftest import cpf_valido, novo_aluno

CPF_NOVO = cpf_valido(500000001)
CHAVE_PARCEIRO, CHAVE_UNIDADE = "chave-parceiro-sintetica-1234", "chave-unidade-sintetica-5678"
ENDPOINT = "https://admin.staging.totalpass.com/api/v1/webhook_confirmations/TOKEN-SINTETICO-1"


class Servidor:
    """TotalPass falso: confirmação do check-in, auth e webhooks."""

    def __init__(self, confirmar_status=200, confirmar_corpo=None, webhooks=None):
        self.confirmar_status, self.confirmar_corpo = confirmar_status, confirmar_corpo
        self.webhooks = webhooks or []
        self.chamadas: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.chamadas.append(request)
        caminho = request.url.path
        if "/webhook_confirmations/" in caminho:
            if self.confirmar_status == 200:
                return httpx.Response(200, text='"1"')
            return httpx.Response(self.confirmar_status, json=self.confirmar_corpo or {"message": "not found"})
        if caminho == "/partner/auth":
            corpo = json.loads(request.content)
            if corpo != {"partner_api_key": CHAVE_PARCEIRO, "place_api_key": CHAVE_UNIDADE}:
                return httpx.Response(401, json={"message": "Invalid credentials"})
            return httpx.Response(201, json={"token": "jwt-sintetico"})
        if request.headers.get("authorization") != "Bearer jwt-sintetico":
            return httpx.Response(401, json={"statusCode": 401, "message": "Unauthorized"})
        if caminho == "/partner/webhook/get":
            return httpx.Response(200, json={"webhooks": self.webhooks})
        if caminho in ("/partner/webhook/create", "/partner/webhook/update"):
            self.webhooks = [json.loads(request.content)]
            return httpx.Response(201 if caminho.endswith("create") else 200, json={"status": "success"})
        return httpx.Response(404)


def instalar(servidor: Servidor) -> Servidor:
    totalpass.definir_fabrica_cliente(lambda: totalpass.ClienteTotalpass(transport=httpx.MockTransport(servidor)))
    return servidor


def aviso(cpf=CPF_NOVO, *, endpoint=ENDPOINT, nome="Joana Sintetica", email="joana@exemplo.invalid",
          fone="(15) 99876-5432"):
    inicio = agora()
    return {
        "type": "CHECK_IN_CREATED",
        "endpoint": endpoint,
        "check_in": {"started_at": inicio.isoformat(), "plan_code": "TP1",
                     "expires_at": (inicio + timedelta(minutes=10)).isoformat()},
        "place": {"place": "PLACE-UUID", "name": "Unidade Teste", "code": "DVP-HML-382"},
        "user": {"name": nome, "email": email, "phone": fone, "document_number": cpf, "document_type": "cpf",
                 "code": "EQ2B3FBK"},
    }


@pytest.fixture
def tp(client, db, base, full):
    r = client.put(f"/api/integracoes/totalpass/{base.unidade.id}", headers=full, json={
        "ativo": True, "ambiente": "teste", "criar_aluno_automatico": True,
        "partner_api_key": CHAVE_PARCEIRO, "place_api_key": CHAVE_UNIDADE})
    assert r.status_code == 200, r.text
    assert r.json()["ambiente"] == "teste"
    tok = client.post(f"/api/integracoes/totalpass/{base.unidade.id}/token-webhook", headers=full).json()["valor"]
    return type("TP", (), {"unidade": base.unidade, "servico": base.servico, "token": tok, "full": full,
                           "url": f"/api/webhooks/totalpass/checkin/{tok}"})


def ultimo_evento(db) -> TotalpassEvento:
    db.expire_all()
    return db.scalars(select(TotalpassEvento).order_by(TotalpassEvento.id.desc())).first()


# ------------------------------------------------------------------------------------------------ webhook
def test_aluno_novo_e_cadastrado_e_checkin_confirmado(client, db, tp):
    srv = instalar(Servidor())
    r = client.post(tp.url, json=aviso())
    assert r.status_code == 200, r.text
    corpo = r.json()
    assert corpo["ok"] and corpo["resultado"] == "processado" and corpo["aluno_novo"]
    db.expire_all()
    aluno = db.scalar(select(Aluno).where(Aluno.cpf == CPF_NOVO))
    assert aluno is not None and aluno.nome == "Joana Sintetica" and aluno.email == "joana@exemplo.invalid"
    assert aluno.unidade_id == tp.unidade.id
    assert db.scalar(select(AlunoTelefone).where(AlunoTelefone.aluno_id == aluno.id)) is not None
    # confirmou no endpoint que veio no aviso
    assert [str(c.url) for c in srv.chamadas] == [ENDPOINT]
    ev = ultimo_evento(db)
    assert ev.resultado == "processado" and ev.aluno_id == aluno.id and ev.slot_id == "EQ2B3FBK"
    reg = db.scalar(select(RegistroAcesso).where(RegistroAcesso.aluno_id == aluno.id))
    assert reg is not None and reg.permitido and reg.metodo == MetodoAcesso.totalpass


def test_aluno_existente_pelo_cpf_nao_duplica(client, db, tp):
    instalar(Servidor())
    existente = novo_aluno(db, tp.unidade.id, "Aluna Antiga", 1)
    db.commit()
    r = client.post(tp.url, json=aviso(cpf=existente.cpf))
    assert r.json()["aluno_id"] == existente.id and not r.json()["aluno_novo"]
    db.expire_all()
    assert db.scalar(select(Aluno).where(Aluno.cpf == existente.cpf)).nome == "Aluna Antiga"


def test_mesmo_aviso_duas_vezes_e_idempotente(client, db, tp):
    srv = instalar(Servidor())
    client.post(tp.url, json=aviso())
    r = client.post(tp.url, json=aviso())
    assert r.json()["resultado"] == "duplicado"
    assert len(srv.chamadas) == 1
    assert len(db.scalars(select(RegistroAcesso)).all()) == 1


def test_checkin_expirado_fica_com_erro_mas_aluno_fica_cadastrado(client, db, tp):
    instalar(Servidor(confirmar_status=422, confirmar_corpo={"errors": [{
        "status": "422", "title": "Validation Error", "detail": "x",
        "source": {"message": "Tempo de check-in expirado!", "label": "check_in_expired_alert"}}]}))
    r = client.post(tp.url, json=aviso())
    assert r.status_code == 200 and not r.json()["ok"]
    assert "expirou" in r.json()["mensagem"]
    db.expire_all()
    assert db.scalar(select(Aluno).where(Aluno.cpf == CPF_NOVO)) is not None
    assert db.scalars(select(RegistroAcesso)).first() is None
    # reenviar depois de um erro tenta de novo (não fica preso como duplicado)
    instalar(Servidor())
    assert client.post(tp.url, json=aviso()).json()["resultado"] == "processado"


def test_endpoint_fora_do_totalpass_nao_e_chamado(client, db, tp):
    srv = instalar(Servidor())
    for url in ("https://evil.example.com/x", "http://admin.totalpass.com/x", "https://totalpass.com.evil.io/x"):
        r = client.post(tp.url, json=aviso(endpoint=url))
        assert not r.json()["ok"]
    assert srv.chamadas == []


def test_cpf_invalido_nao_cria_aluno(client, db, tp):
    instalar(Servidor())
    r = client.post(tp.url, json=aviso(cpf="12345678900"))
    assert not r.json()["ok"] and "CPF" in r.json()["mensagem"]
    db.expire_all()
    assert db.scalars(select(Aluno)).first() is None


def test_criacao_automatica_desligada(client, db, tp):
    instalar(Servidor())
    cfg = db.scalar(select(TotalpassConfig))
    cfg.criar_aluno_automatico = False
    db.commit()
    r = client.post(tp.url, json=aviso())
    assert not r.json()["ok"] and "desligado" in r.json()["mensagem"]


def test_token_errado_no_caminho_403(client, tp):
    instalar(Servidor())
    assert client.post("/api/webhooks/totalpass/checkin/tpw_errado", json=aviso()).status_code == 403


def test_checkin_tambem_aceito_na_rota_com_cabecalho(client, db, tp):
    instalar(Servidor())
    r = client.post("/api/webhooks/totalpass", json=aviso(), headers={"X-Totalpass-Token": tp.token})
    assert r.status_code == 200 and r.json()["resultado"] == "processado"


def test_marca_presenca_na_aula_de_agora(client, db, tp):
    instalar(Servidor())
    aluno = novo_aluno(db, tp.unidade.id, "Aluna Com Aula", 2)
    local = agora().astimezone(totalpass.FUSO)
    inicio = (local + timedelta(minutes=30)).replace(second=0, microsecond=0)
    sessao, _ = agenda.obter_ou_criar_sessao(db, unidade_id=tp.unidade.id, tipo_servico_id=tp.servico.id,
                                             profissional_id=None, data=inicio.date(), hora_inicio=inicio.time())
    reserva = agenda.criar_reserva(db, aluno.id, sessao.id)
    db.commit()
    if inicio.date() != local.date():
        pytest.skip("perto da meia-noite: a aula cairia no dia seguinte")
    r = client.post(tp.url, json=aviso(cpf=aluno.cpf))
    assert r.json()["resultado"] == "processado"
    db.expire_all()
    res = db.get(Reserva, reserva.id)
    assert StatusReserva(res.status) == StatusReserva.RESERVADA and res.confirmada_em is not None
    assert ultimo_evento(db).reserva_id == reserva.id


# ------------------------------------------------------------------------------------------------ registrar webhook
def test_registrar_webhook_cria_e_depois_atualiza(client, db, tp):
    srv = instalar(Servidor())
    url = f"/api/integracoes/totalpass/{tp.unidade.id}/registrar-webhook"
    r = client.post(url, headers=tp.full, json={"endereco_publico": "https://estudio.exemplo.com.br"})
    assert r.status_code == 200, r.text
    assert srv.webhooks == [{"webhook_url": f"https://estudio.exemplo.com.br/api/webhooks/totalpass/checkin/{tp.token}",
                             "webhook_type": "CHECKIN"}]
    r = client.post(url, headers=tp.full, json={"endereco_publico": "https://estudio.exemplo.com.br/"})
    assert r.status_code == 200
    assert any(c.url.path == "/partner/webhook/update" for c in srv.chamadas)
    # ambiente de teste usa os hosts de staging
    assert all(c.url.host.endswith("staging.totalpass.com") for c in srv.chamadas)
    db.expire_all()
    assert db.scalar(select(TotalpassConfig)).webhook_registrado_em is not None


def test_registrar_webhook_chave_errada_502_sem_vazar(client, db, tp):
    instalar(Servidor())
    client.put(f"/api/integracoes/totalpass/{tp.unidade.id}", headers=tp.full,
               json={"ambiente": "teste", "partner_api_key": "outra-chave-qualquer-0000"})
    r = client.post(f"/api/integracoes/totalpass/{tp.unidade.id}/registrar-webhook", headers=tp.full,
                    json={"endereco_publico": "https://estudio.exemplo.com.br"})
    assert r.status_code == 502 and "outra-chave" not in r.text


def test_registrar_webhook_exige_https(client, tp):
    r = client.post(f"/api/integracoes/totalpass/{tp.unidade.id}/registrar-webhook", headers=tp.full,
                    json={"endereco_publico": "http://estudio.exemplo.com.br"})
    assert r.status_code == 422


def test_registrar_webhook_so_full(client, tp, secretaria):
    r = client.post(f"/api/integracoes/totalpass/{tp.unidade.id}/registrar-webhook", headers=secretaria,
                    json={"endereco_publico": "https://estudio.exemplo.com.br"})
    assert r.status_code == 403


# ------------------------------------------------------------------------------------------------ tela inicial
def test_checkins_de_hoje_para_a_tela_inicial(client, db, tp, secretaria, professor):
    instalar(Servidor())
    client.post(tp.url, json=aviso())
    r = client.get("/api/integracoes/totalpass/checkins-hoje", headers=secretaria)
    assert r.status_code == 200, r.text
    c = r.json()
    assert c["configurado"] and c["total"] == 1 and c["confirmados"] == 1 and c["novos"] == 1
    assert c["itens"][0]["aluno_nome"] == "Joana Sintetica" and c["itens"][0]["confirmado"]
    assert client.get("/api/integracoes/totalpass/checkins-hoje", headers=professor).status_code == 403


def test_checkins_de_hoje_sem_totalpass(client, base, full):
    c = client.get("/api/integracoes/totalpass/checkins-hoje", headers=full).json()
    assert c == {"configurado": False, "total": 0, "confirmados": 0, "novos": 0, "itens": []}


def test_host_permitido():
    assert checkin.host_permitido("https://admin.totalpass.com/api/v1/webhook_confirmations/x")
    assert checkin.host_permitido("https://admin.staging.totalpass.com/x")
    assert not checkin.host_permitido("https://totalpass.com.attacker.io/x")
    assert not checkin.host_permitido("http://admin.totalpass.com/x")
