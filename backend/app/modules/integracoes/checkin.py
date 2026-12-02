"""TotalPass: check-in (API de controle de acesso, dev.totalpass.com > Access Control).

Fluxo:
1. O aluno faz check-in no app do TotalPass.
2. O TotalPass envia `CHECK_IN_CREATED` ao webhook do tipo CHECKIN registrado por `registrar_webhook`.
3. Achamos o aluno pelo CPF ou o cadastramos com os dados do TotalPass (nome, CPF, e-mail, telefone).
4. Confirmamos o check-in chamando o `endpoint` que veio no aviso (só hosts do TotalPass, para evitar SSRF).
5. Marcamos "chegou" na aula de agora, se houver, e registramos a entrada no controle de acesso
   (método `totalpass`), que aparece na tela inicial e em Controle de acesso.

O aluno novo fica cadastrado mesmo se a confirmação falhar: ele pode refazer o check-in no app.
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import audit
from app.core.db import agora as agora_utc
from app.domain.documentos import so_digitos
from app.modules.agenda import servico as agenda
from app.modules.agenda.models import AulaSessao, Reserva, StatusReserva
from app.modules.alunos.models import Aluno, StatusAluno
from app.modules.integracoes import totalpass as tp
from app.modules.integracoes.models import TotalpassConfig, TotalpassEvento

log = logging.getLogger(__name__)

TIPO_CHECKIN = "CHECK_IN_CREATED"
# O endpoint de confirmação vem no próprio aviso. Só chamamos hosts do TotalPass.
HOSTS_VALIDACAO = ("totalpass.com", "totalpass.com.br", "totalpass.com.mx")
JANELA_AULA_ANTES = timedelta(minutes=90)  # aula que começa até 90 min depois do check-in
JANELA_AULA_DEPOIS = timedelta(minutes=60)  # ou que começou há até 60 min
MOTIVOS_422 = {
    "check_in_not_available": "O TotalPass diz que este check-in não está mais disponível.",
    "check_in_expired_alert": "O check-in expirou no TotalPass. Peça para o aluno fazer um novo check-in no app.",
}


def eh_checkin(payload: dict) -> bool:
    return str(payload.get("type") or "").upper() == TIPO_CHECKIN


def chave(payload: dict) -> str:
    """Idempotência: o `endpoint` de confirmação é único por check-in (traz o token dele)."""
    base = str(payload.get("endpoint") or "") or json.dumps(payload, sort_keys=True, default=str)
    return "ck:" + hashlib.sha256(base.encode()).hexdigest()[:40]


def host_permitido(url: str) -> bool:
    try:
        u = urlsplit(url)
    except ValueError:
        return False
    host = (u.hostname or "").lower()
    return u.scheme == "https" and any(host == h or host.endswith("." + h) for h in HOSTS_VALIDACAO)


def confirmar(cfg: TotalpassConfig, endpoint: str) -> str | None:
    """Confirma o check-in no TotalPass. Devolve None se foi aceito; senão, a mensagem (sem segredo)."""
    if not endpoint:
        return "O aviso do TotalPass veio sem o endereço de confirmação do check-in."
    if not host_permitido(endpoint):
        return "Endereço de confirmação do check-in fora do TotalPass; não foi chamado."
    c = tp.cliente_da_config(cfg)
    try:
        resp = c.validar_checkin(endpoint)
        if resp.status_code in (401, 403):  # a documentação não pede token; se pedir, autentica e tenta de novo
            pk, lk = tp._chaves(cfg)
            resp = c.validar_checkin(endpoint, c.autenticar_checkin(pk, lk))
    except Exception as exc:  # noqa: BLE001 - traduzido para mensagem segura
        return str(tp._traduzir_http(exc))
    finally:
        c.fechar()
    if 200 <= resp.status_code < 300:
        return None
    if resp.status_code == 404:
        return "O TotalPass não encontrou este check-in."
    if resp.status_code == 422:
        try:
            erros = resp.json().get("errors") or []
            label = str(((erros[0] or {}).get("source") or {}).get("label") or "")
        except (ValueError, AttributeError, IndexError, TypeError):
            label = ""
        return MOTIVOS_422.get(label, "O TotalPass recusou a confirmação do check-in.")
    return f"O TotalPass respondeu com erro {resp.status_code} ao confirmar o check-in."


def _reserva_de_agora(db: Session, aluno: Aluno, agora: datetime) -> Reserva | None:
    local = agora.astimezone(tp.FUSO).replace(tzinfo=None)
    candidatas = db.execute(
        select(Reserva, AulaSessao).join(AulaSessao, AulaSessao.id == Reserva.aula_sessao_id).where(
            Reserva.aluno_id == aluno.id, AulaSessao.data == local.date(),
            Reserva.status.in_([StatusReserva.RESERVADA, StatusReserva.PENDENTE]))).all()
    melhor, distancia = None, None
    for reserva, sessao in candidatas:
        inicio = datetime.combine(sessao.data, sessao.hora_inicio)
        if local - JANELA_AULA_DEPOIS <= inicio <= local + JANELA_AULA_ANTES:
            d = abs((inicio - local).total_seconds())
            if distancia is None or d < distancia:
                melhor, distancia = reserva, d
    return melhor


def _entrada(db: Session, aluno: Aluno, agora: datetime) -> int | None:
    """Marca "chegou" na aula de agora (se houver) e registra a entrada no controle de acesso."""
    from app.modules.acesso import servico as acesso
    from app.modules.acesso.models import MetodoAcesso

    reserva = _reserva_de_agora(db, aluno, agora)
    presenca = False
    if reserva is not None:
        try:
            with agenda.savepoint(db):
                agenda.aplicar_acao_presenca(db, reserva.id, "chegou", agora=agora)
            presenca = True
        except agenda.ErroAgenda as e:  # ex.: aula lotada ao transformar PENDENTE em RESERVADA
            log.warning("Check-in TotalPass: presença não registrada na reserva %s: %s", reserva.id, e)
    permanencia = acesso.obter_config(db).permanencia_livre_min or 90
    reg = acesso.novo_registro(db, aluno=aluno, permitido=True, codigo="totalpass", motivo="Check-in TotalPass confirmado",
                               metodo=MetodoAcesso.totalpass, agora=agora)
    reg.reserva_id = reserva.id if reserva else None
    reg.presenca_registrada = presenca
    reg.previsto_sair = agora + timedelta(minutes=permanencia)
    db.flush()
    return reserva.id if reserva else None


@dataclass
class Resultado:
    evento_id: int
    resultado: str  # processado (confirmado) | duplicado | erro
    aluno_id: int | None = None
    reserva_id: int | None = None
    aluno_novo: bool = False
    mensagem: str | None = None


def processar(db: Session, cfg: TotalpassConfig, payload: dict, *, origem: str = "webhook",
              agora: datetime | None = None) -> Resultado:
    """CHECK_IN_CREATED → aluno (acha pelo CPF ou cadastra) → confirma no TotalPass → presença/entrada. Faz commit."""
    agora = agora or agora_utc()
    user = payload.get("user") if isinstance(payload.get("user"), dict) else {}
    cpf = so_digitos(user.get("document_number"))[:20]
    k = chave(payload)
    ev = db.scalars(select(TotalpassEvento).where(TotalpassEvento.event_id == k).order_by(TotalpassEvento.id.desc())).first()
    if ev is not None and ev.resultado in tp.RESULTADOS_FINAIS:
        return Resultado(ev.id, "duplicado", ev.aluno_id, ev.reserva_id, mensagem="Check-in já confirmado.")
    if ev is None:
        ev = TotalpassEvento(event_id=k, status=TIPO_CHECKIN, documento_usuario=cpf, recebido_em=agora)
        db.add(ev)
    ev.payload, ev.origem, ev.erro, ev.resultado, ev.processado_em = payload, origem, None, None, None
    ev.slot_id = tp._texto(user.get("code"), 100) or None  # código do usuário no TotalPass
    db.flush()

    novo = False
    try:
        with agenda.savepoint(db):
            aluno = tp._achar_aluno(db, cpf)
            if aluno is None:
                if not cfg.criar_aluno_automatico:
                    raise tp.ErroTotalpass("Aluno não encontrado pelo CPF e o cadastro automático está desligado.")
                aluno = tp._criar_aluno(db, cfg, user, cpf)
                novo = True
            elif StatusAluno(aluno.status) != StatusAluno.ATIVO:
                aluno.status = StatusAluno.ATIVO  # voltou a treinar pelo TotalPass
                audit.registrar(db, usuario=None, acao="totalpass.aluno_reativar", entidade="aluno", entidade_id=aluno.id,
                                descricao=f"Aluno {aluno.nome} reativado por check-in do TotalPass")
    except tp.ErroTotalpass as exc:
        ev.resultado, ev.erro = "erro", str(exc)
        db.commit()
        return Resultado(ev.id, "erro", mensagem=str(exc))
    ev.aluno_id = aluno.id
    db.commit()  # o aluno fica cadastrado mesmo se a confirmação falhar

    falha = confirmar(cfg, str(payload.get("endpoint") or ""))
    if falha:
        ev.resultado, ev.erro = "erro", falha
        audit.registrar(db, usuario=None, acao="totalpass.checkin", entidade="aluno", entidade_id=aluno.id,
                        descricao=f"Check-in TotalPass NÃO confirmado ({aluno.nome}): {falha}")
        db.commit()
        return Resultado(ev.id, "erro", aluno.id, aluno_novo=novo, mensagem=falha)
    reserva_id = _entrada(db, aluno, agora)
    ev.resultado, ev.reserva_id, ev.processado_em = "processado", reserva_id, agora_utc()
    audit.registrar(db, usuario=None, acao="totalpass.checkin", entidade="aluno", entidade_id=aluno.id,
                    descricao=f"Check-in TotalPass confirmado ({aluno.nome})" + (" — aluno novo" if novo else ""))
    db.commit()
    return Resultado(ev.id, "processado", aluno.id, reserva_id, novo)


def registrar_webhook(cfg: TotalpassConfig, url: str) -> str:
    """Registra (ou atualiza) no TotalPass o webhook CHECKIN desta unidade. Devolve "criado" | "atualizado"."""
    pk, lk = tp._chaves(cfg)
    c = tp.cliente_da_config(cfg)
    try:
        return c.registrar_webhook(c.autenticar_checkin(pk, lk), url)
    except Exception as exc:  # noqa: BLE001
        raise tp._traduzir_http(exc) from None
    finally:
        c.fechar()
