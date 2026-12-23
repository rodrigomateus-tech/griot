import argparse
import base64
import binascii
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
import hashlib
import os
from pathlib import Path
import sys
import threading
from typing import Any, Literal
import uuid

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse
from google import genai
from google.genai import types
from pydantic import BaseModel, Field

from .cli import (
    ESPERAS_RETRY_503,
    MODELO_PADRAO,
    _eh_erro_503,
    carregar_config,
    enviar_com_retry,
    resolver_dir_configurado,
)
from .contexto import carregar_contexto, montar_system_instruction, raiz_projeto
from .ferramentas import (
    DIR_PADRAO,
    configurar_diretorio_permitido,
    gravar_arquivo_aprovado,
    pasta_permitida,
    preparar_proposta_arquivo,
    propor_e_gravar_arquivo,
    resolver_caminho_seguro,
)

HOST_PADRAO = "127.0.0.1"
PORTA_PADRAO = 8000
MAX_IMAGE_BYTES = 5 * 1024 * 1024  # 5 MB
MAX_BASE64_CHARS = (MAX_IMAGE_BYTES * 4 // 3) + 1024
MAX_PREVIEW_BYTES = 1024 * 1024  # 1 MB para prévia de arquivo da pasta segura
MAX_PASTA_ARQUIVOS = 200
ALLOWED_IMAGE_MIME_TYPES = {
    "image/png",
    "image/jpeg",
    "image/webp",
    "image/gif",
}
MAX_AUTO_TOOL_ROUNDS = 5

STATIC_DIR = Path(__file__).resolve().parent / "static"
INDEX_HTML_PATH = STATIC_DIR / "index.html"
LOGO_PATH = STATIC_DIR / "assets" / "griot-logo.png"


class ImagemAnexo(BaseModel):
    data_base64: str = Field(..., min_length=1)
    mime_type: str = Field(default="image/png")
    filename: str = Field(default="imagem.png", max_length=255)


class ChatRequest(BaseModel):
    conversation_id: str = Field(default="default", min_length=1, max_length=64)
    message: str = Field(default="", max_length=40000)
    image: ImagemAnexo | None = None
    images: list[ImagemAnexo] | None = None


class DecisaoPropostaRequest(BaseModel):
    decisao: Literal["aprovar", "editar", "cancelar"]
    ajuste: str = Field(default="", max_length=8000)
    conteudo_editado: str | None = None


class SalvarIdeiaRequest(BaseModel):
    conteudo: str = Field(default="", max_length=500000)
    base_hash: str | None = None
    base_mtime_ns: int | None = None
    forcar: bool = False


@dataclass
class PropostaPendente:
    id: str
    conversation_id: str
    tool_name: str
    call_id: str | None
    caminho_relativo: str
    caminho: str
    existe: bool
    acao: str
    resumo: str
    conteudo: str
    conteudo_anterior: str | None
    previa: str
    tamanho_chars: int
    tamanho_bytes: int
    qtd_linhas: int
    status: str = "pendente"
    ajuste: str = ""
    mensagem_resultado: str = ""
    tool_response: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "conversation_id": self.conversation_id,
            "caminho_relativo": self.caminho_relativo,
            "caminho": self.caminho,
            "existe": self.existe,
            "acao": self.acao,
            "resumo": self.resumo,
            "conteudo": self.conteudo,
            "conteudo_anterior": self.conteudo_anterior,
            "previa": self.previa,
            "tamanho_chars": self.tamanho_chars,
            "tamanho_bytes": self.tamanho_bytes,
            "qtd_linhas": self.qtd_linhas,
            "status": self.status,
            "ajuste": self.ajuste,
            "mensagem_resultado": self.mensagem_resultado,
        }


@dataclass
class TurnoFerramentasPendente:
    propostas: dict[str, PropostaPendente] = field(default_factory=dict)
    respostas_imediatas: list[types.Part] = field(default_factory=list)

    def todas_decididas(self) -> bool:
        return all(p.tool_response is not None for p in self.propostas.values())

    def pendentes_restantes(self) -> int:
        return sum(1 for p in self.propostas.values() if p.tool_response is None)

    def montar_partes_resposta(self) -> list[types.Part]:
        partes = list(self.respostas_imediatas)
        for proposta in self.propostas.values():
            if proposta.tool_response is not None:
                partes.append(
                    types.Part.from_function_response(
                        name=proposta.tool_name,
                        response=proposta.tool_response,
                        id=proposta.call_id,
                    )
                )
        return partes


@dataclass
class ConversaSessao:
    chat: Any = None
    turno_pendente: TurnoFerramentasPendente | None = None


def _validar_assinatura_imagem(raw: bytes, mime_type: str) -> bool:
    if mime_type == "image/png":
        return raw.startswith(b"\x89PNG\r\n\x1a\n")
    if mime_type == "image/jpeg":
        return raw.startswith(b"\xff\xd8\xff")
    if mime_type == "image/gif":
        return raw.startswith((b"GIF87a", b"GIF89a"))
    if mime_type == "image/webp":
        return len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP"
    return False


def _decodificar_imagem(anexo: ImagemAnexo) -> tuple[bytes, str]:
    bruto = (anexo.data_base64 or "").strip()
    mime = (anexo.mime_type or "").strip().lower()

    if bruto.startswith("data:"):
        cabecalho, sep, corpo = bruto.partition(",")
        if not sep or ";base64" not in cabecalho.lower():
            raise HTTPException(
                status_code=400,
                detail="Formato de imagem base64 inválido.",
            )
        mime_cabecalho = cabecalho[5:].split(";", 1)[0].strip().lower()
        if mime_cabecalho:
            mime = mime_cabecalho
        bruto = corpo.strip()

    if mime == "image/jpg":
        mime = "image/jpeg"

    if mime not in ALLOWED_IMAGE_MIME_TYPES:
        tipos = ", ".join(sorted(ALLOWED_IMAGE_MIME_TYPES))
        raise HTTPException(
            status_code=400,
            detail=f"Tipo de imagem não suportado ({mime or 'desconhecido'}). Use: {tipos}.",
        )

    if len(bruto) > MAX_BASE64_CHARS:
        limite_mb = MAX_IMAGE_BYTES // (1024 * 1024)
        raise HTTPException(
            status_code=413,
            detail=f"Imagem excede o limite máximo de {limite_mb} MB.",
        )

    try:
        raw = base64.b64decode(bruto, validate=True)
    except (binascii.Error, ValueError) as erro:
        raise HTTPException(
            status_code=400,
            detail="Não foi possível decodificar a imagem anexada.",
        ) from erro

    if not raw:
        raise HTTPException(status_code=400, detail="Imagem anexada está vazia.")

    if len(raw) > MAX_IMAGE_BYTES:
        limite_mb = MAX_IMAGE_BYTES // (1024 * 1024)
        raise HTTPException(
            status_code=413,
            detail=f"Imagem excede o limite máximo de {limite_mb} MB.",
        )

    if not _validar_assinatura_imagem(raw, mime):
        raise HTTPException(
            status_code=400,
            detail="O arquivo enviado não corresponde a uma imagem válida.",
        )

    return raw, mime


def _extrair_texto_resposta(response: Any) -> str:
    if not response or not getattr(response, "candidates", None):
        return ""
    content = getattr(response.candidates[0], "content", None)
    parts = getattr(content, "parts", None) or []
    blocos: list[str] = []
    for part in parts:
        texto = getattr(part, "text", None)
        if texto and not getattr(part, "thought", False):
            blocos.append(texto)
    return "".join(blocos).strip()


def _origem_diretorio_seguro(diretorio_cli: str | None) -> str:
    if diretorio_cli and diretorio_cli.strip():
        return "--dir"
    if (os.getenv("GRIOT_DIR") or "").strip():
        return "GRIOT_DIR"
    return "padrão"


def _ler_meta_ideia() -> dict[str, Any]:
    ideia_path = raiz_projeto().resolve() / "IDEIA.md"
    if not ideia_path.is_file():
        return {
            "existe": False,
            "conteudo": "",
            "hash": "",
            "mtime_ns": 0,
            "caracteres": 0,
        }
    raw = ideia_path.read_bytes()
    conteudo = raw.decode("utf-8", errors="replace")
    digest = hashlib.sha256(raw).hexdigest()
    stat = ideia_path.stat()
    return {
        "existe": True,
        "conteudo": conteudo,
        "hash": digest,
        "mtime_ns": stat.st_mtime_ns,
        "caracteres": len(conteudo),
    }


class GriotWebSession:
    def __init__(self, diretorio_alvo: str | None = None) -> None:
        self._lock = threading.Lock()
        self._diretorio_cli = (
            diretorio_alvo.strip() if diretorio_alvo and diretorio_alvo.strip() else None
        )
        self._client: genai.Client | None = None
        self._modelo: str = MODELO_PADRAO
        self._conversas: dict[str, ConversaSessao] = {}
        self._backups_gravados: dict[str, tuple[str, str]] = {}

        load_dotenv(raiz_projeto() / ".env")
        dir_resolvido = resolver_dir_configurado(self._diretorio_cli)
        self._pasta_ativa = configurar_diretorio_permitido(dir_resolvido)

    def _dir_exibicao(self) -> str:
        raiz = raiz_projeto().resolve()
        pasta = pasta_permitida()
        if pasta.is_relative_to(raiz):
            return f"{pasta.relative_to(raiz).as_posix()}/"
        return pasta.as_posix()

    def fechar(self) -> None:
        with self._lock:
            self._fechar_cliente_sem_lock()

    def _fechar_cliente_sem_lock(self) -> None:
        if self._client is not None and hasattr(self._client, "close"):
            try:
                self._client.close()
            except Exception:
                pass
        self._client = None
        self._conversas.clear()

    def _todas_propostas_pendentes_sem_lock(self) -> list[dict[str, Any]]:
        resultado: list[dict[str, Any]] = []
        for conv in self._conversas.values():
            if conv.turno_pendente is not None:
                for p in conv.turno_pendente.propostas.values():
                    resultado.append(p.to_dict())
        return resultado

    def _montar_system_instruction_atual(self) -> str:
        agent_txt, ideia_txt = carregar_contexto()
        return montar_system_instruction(
            agent_txt,
            ideia_txt,
            diretorio_alvo=self._dir_exibicao(),
            modo="web",
        )

    def _atualizar_system_instruction_chats_sem_lock(self) -> None:
        if not self._conversas:
            return
        try:
            nova_instrucao = self._montar_system_instruction_atual()
        except FileNotFoundError:
            return
        for conv in self._conversas.values():
            chat = conv.chat
            cfg = getattr(chat, "_config", None) if chat is not None else None
            if cfg is not None and hasattr(cfg, "system_instruction"):
                cfg.system_instruction = nova_instrucao

    def obter_status(self) -> dict[str, Any]:
        with self._lock:
            load_dotenv(raiz_projeto() / ".env", override=False)
            raiz = raiz_projeto().resolve()
            agent_path = raiz / "AGENT.md"
            agent_ok = agent_path.is_file()
            agent_chars = len(agent_path.read_text(encoding="utf-8")) if agent_ok else 0

            meta_ideia = _ler_meta_ideia()
            ideia_ok = bool(meta_ideia["existe"])

            api_key_ok = False
            api_erro = ""
            modelo = (os.getenv("LLM_MODEL") or MODELO_PADRAO).strip() or MODELO_PADRAO
            try:
                _, modelo = carregar_config()
                api_key_ok = True
            except RuntimeError as erro:
                api_erro = str(erro)

            dir_exibicao = self._dir_exibicao()
            pasta_ativa = pasta_permitida()

            return {
                "nome": "Griot",
                "modelo": modelo,
                "pronto": agent_ok and ideia_ok and api_key_ok,
                "agent_md": {
                    "presente": agent_ok,
                    "caminho": "AGENT.md",
                    "caracteres": agent_chars,
                },
                "ideia_md": {
                    "presente": ideia_ok,
                    "caminho": "IDEIA.md",
                    "caracteres": meta_ideia["caracteres"],
                    "hash": meta_ideia["hash"],
                    "mtime_ns": meta_ideia["mtime_ns"],
                },
                "pasta_segura": {
                    "exibicao": dir_exibicao,
                    "caminho_absoluto": pasta_ativa.as_posix(),
                    "origem": _origem_diretorio_seguro(self._diretorio_cli),
                    "existe": pasta_ativa.exists(),
                },
                "api": {
                    "configurada": api_key_ok,
                    "erro": api_erro,
                },
                "logo_disponivel": LOGO_PATH.is_file(),
                "limites": {
                    "max_image_bytes": MAX_IMAGE_BYTES,
                    "allowed_image_types": sorted(ALLOWED_IMAGE_MIME_TYPES),
                },
                "propostas_pendentes": self._todas_propostas_pendentes_sem_lock(),
            }

    def listar_arquivos_pasta(self) -> dict[str, Any]:
        with self._lock:
            base = pasta_permitida()
            dir_exibicao = self._dir_exibicao()
            arquivos: list[dict[str, Any]] = []

            if base.exists() and base.is_dir():
                encontrados: list[Path] = []
                for item in base.rglob("*"):
                    if not item.is_file():
                        continue
                    try:
                        resolvido = item.resolve()
                    except OSError:
                        continue
                    if not resolvido.is_relative_to(base):
                        continue
                    encontrados.append(item)

                encontrados.sort(key=lambda p: p.relative_to(base).as_posix().lower())

                for item in encontrados[:MAX_PASTA_ARQUIVOS]:
                    rel = item.relative_to(base).as_posix()
                    try:
                        stat = item.stat()
                    except OSError:
                        continue
                    linhas: int | None = None
                    if stat.st_size <= 512 * 1024:
                        try:
                            texto = item.read_text(encoding="utf-8")
                            linhas = len(texto.splitlines()) if texto else 0
                        except UnicodeDecodeError:
                            linhas = None
                    arquivos.append(
                        {
                            "nome": rel,
                            "caminho": f"{dir_exibicao}{rel}",
                            "tamanho_bytes": stat.st_size,
                            "linhas": linhas,
                            "mtime_ns": stat.st_mtime_ns,
                        }
                    )

            return {
                "pasta_exibicao": dir_exibicao,
                "arquivos": arquivos,
            }

    def ler_arquivo_pasta(self, caminho_relativo: str) -> dict[str, Any]:
        with self._lock:
            base = pasta_permitida()
            try:
                destino = resolver_caminho_seguro(caminho_relativo)
            except ValueError as erro:
                raise HTTPException(status_code=403, detail=str(erro)) from erro

            if not destino.is_file():
                raise HTTPException(
                    status_code=404,
                    detail=f"Arquivo não encontrado na pasta segura: {caminho_relativo}",
                )

            stat = destino.stat()
            if stat.st_size > MAX_PREVIEW_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail="Arquivo muito grande para prévia (limite de 1 MB).",
                )

            raw = destino.read_bytes()
            try:
                conteudo = raw.decode("utf-8")
                binario = False
            except UnicodeDecodeError:
                conteudo = "(Arquivo binário — prévia em texto indisponível.)"
                binario = True

            nome_rel = destino.relative_to(base).as_posix()
            dir_exibicao = self._dir_exibicao()
            return {
                "nome": nome_rel,
                "caminho": f"{dir_exibicao}{nome_rel}",
                "conteudo": conteudo,
                "binario": binario,
                "linhas": (len(conteudo.splitlines()) if conteudo else 0) if not binario else 0,
                "tamanho_bytes": stat.st_size,
                "mtime_ns": stat.st_mtime_ns,
            }

    def ler_ideia(self) -> dict[str, Any]:
        with self._lock:
            return _ler_meta_ideia()

    def salvar_ideia(self, payload: SalvarIdeiaRequest) -> dict[str, Any]:
        with self._lock:
            atual = _ler_meta_ideia()
            if not payload.forcar:
                hash_divergente = (
                    payload.base_hash is not None and payload.base_hash != atual["hash"]
                )
                mtime_divergente = (
                    payload.base_mtime_ns is not None
                    and payload.base_mtime_ns != atual["mtime_ns"]
                )
                if hash_divergente or mtime_divergente:
                    return JSONResponse(
                        status_code=409,
                        content={
                            "detail": "O IDEIA.md foi alterado no disco fora do Griot.",
                            "conflito": True,
                            "disco": atual,
                        },
                    )

            ideia_path = raiz_projeto().resolve() / "IDEIA.md"
            ideia_path.write_text(payload.conteudo, encoding="utf-8")
            novo = _ler_meta_ideia()
            self._atualizar_system_instruction_chats_sem_lock()
            return {"salvo": True, **novo}

    def _garantir_conversa_sem_lock(self, conversation_id: str) -> ConversaSessao:
        conv = self._conversas.get(conversation_id)
        if conv is None:
            conv = ConversaSessao()
            self._conversas[conversation_id] = conv
        return conv

    def _garantir_chat_sem_lock(self, conversation_id: str) -> Any:
        conv = self._garantir_conversa_sem_lock(conversation_id)
        if conv.chat is not None:
            return conv.chat

        try:
            system_instruction = self._montar_system_instruction_atual()
            api_key, modelo = carregar_config()
        except (FileNotFoundError, RuntimeError) as erro:
            raise HTTPException(status_code=400, detail=str(erro)) from erro

        if self._client is None:
            self._client = genai.Client(api_key=api_key)
        self._modelo = modelo
        conv.chat = self._client.chats.create(
            model=modelo,
            config=types.GenerateContentConfig(
                system_instruction=system_instruction,
                tools=[propor_e_gravar_arquivo],
                automatic_function_calling=types.AutomaticFunctionCallingConfig(
                    disable=True
                ),
            ),
        )
        return conv.chat

    def resetar(self) -> dict[str, Any]:
        with self._lock:
            self._fechar_cliente_sem_lock()
        return self.obter_status()

    def apagar_conversa(self, conversation_id: str) -> dict[str, Any]:
        with self._lock:
            removida = self._conversas.pop(conversation_id, None) is not None
        return {"removida": removida, "conversation_id": conversation_id}

    def _executar_turno_modelo_sem_lock(
        self,
        conversation_id: str,
        chat: Any,
        entrada: Any,
    ) -> dict[str, Any]:
        conv = self._garantir_conversa_sem_lock(conversation_id)
        retries_503 = 0
        textos: list[str] = []
        bloqueios: list[dict[str, str]] = []
        entrada_atual = entrada

        def ao_retentar(tentativa: int, total: int, espera: int) -> None:
            nonlocal retries_503
            retries_503 += 1
            print(
                f"[Griot Web] API 503 UNAVAILABLE — retentativa {tentativa}/{total} em {espera}s...",
                file=sys.stderr,
                flush=True,
            )

        for _ in range(MAX_AUTO_TOOL_ROUNDS):
            try:
                resposta = enviar_com_retry(chat, entrada_atual, on_retry=ao_retentar)
            except Exception as erro:
                if _eh_erro_503(erro):
                    raise HTTPException(
                        status_code=503,
                        detail=(
                            "API temporariamente indisponível (503 UNAVAILABLE) "
                            f"após {len(ESPERAS_RETRY_503)} retentativas automáticas. "
                            "Tente novamente em alguns segundos."
                        ),
                    ) from erro
                raise HTTPException(
                    status_code=502,
                    detail=f"Erro na chamada ao modelo: {erro}",
                ) from erro

            texto_turno = _extrair_texto_resposta(resposta)
            if texto_turno:
                textos.append(texto_turno)

            function_calls = resposta.function_calls or []
            if not function_calls:
                conv.turno_pendente = None
                return {
                    "conversation_id": conversation_id,
                    "reply": "\n\n".join(textos).strip(),
                    "proposals": [],
                    "blocked": bloqueios,
                    "retries_503": retries_503,
                }

            propostas_turno: dict[str, PropostaPendente] = {}
            respostas_imediatas: list[types.Part] = []

            for fc in function_calls:
                nome_tool = getattr(fc, "name", "") or ""
                call_id = getattr(fc, "id", None)
                args = dict(getattr(fc, "args", None) or {})

                if nome_tool != "propor_e_gravar_arquivo":
                    respostas_imediatas.append(
                        types.Part.from_function_response(
                            name=nome_tool or "desconhecida",
                            response={
                                "status": "bloqueado",
                                "mensagem": f"Ferramenta não permitida: {nome_tool}.",
                            },
                            id=call_id,
                        )
                    )
                    continue

                caminho_relativo = str(args.get("caminho_relativo", ""))
                conteudo = str(args.get("conteudo", ""))
                resumo = str(args.get("resumo", ""))

                try:
                    destino, meta = preparar_proposta_arquivo(
                        caminho_relativo=caminho_relativo,
                        conteudo=conteudo,
                        resumo=resumo,
                    )
                except ValueError as erro:
                    msg_bloqueio = str(erro)
                    bloqueios.append(
                        {
                            "caminho_solicitado": caminho_relativo or "(vazio)",
                            "mensagem": msg_bloqueio,
                        }
                    )
                    respostas_imediatas.append(
                        types.Part.from_function_response(
                            name=nome_tool,
                            response={"status": "bloqueado", "mensagem": msg_bloqueio},
                            id=call_id,
                        )
                    )
                    continue

                conteudo_anterior: str | None = None
                if destino.is_file():
                    try:
                        conteudo_anterior = destino.read_text(encoding="utf-8", errors="replace")
                    except OSError:
                        conteudo_anterior = None

                proposta_id = uuid.uuid4().hex[:12]
                propostas_turno[proposta_id] = PropostaPendente(
                    id=proposta_id,
                    conversation_id=conversation_id,
                    tool_name=nome_tool,
                    call_id=call_id,
                    caminho_relativo=caminho_relativo,
                    caminho=str(meta["caminho"]),
                    existe=bool(meta["existe"]),
                    acao=str(meta["acao"]),
                    resumo=str(meta["resumo"]),
                    conteudo=conteudo,
                    conteudo_anterior=conteudo_anterior,
                    previa=str(meta["previa"]),
                    tamanho_chars=int(meta["tamanho_chars"]),
                    tamanho_bytes=int(meta["tamanho_bytes"]),
                    qtd_linhas=int(meta["qtd_linhas"]),
                )

            if propostas_turno:
                conv.turno_pendente = TurnoFerramentasPendente(
                    propostas=propostas_turno,
                    respostas_imediatas=respostas_imediatas,
                )
                return {
                    "conversation_id": conversation_id,
                    "reply": "\n\n".join(textos).strip(),
                    "proposals": [p.to_dict() for p in propostas_turno.values()],
                    "blocked": bloqueios,
                    "retries_503": retries_503,
                }

            entrada_atual = respostas_imediatas

        conv.turno_pendente = None
        return {
            "conversation_id": conversation_id,
            "reply": (
                "\n\n".join(textos).strip()
                or "As tentativas de escrita foram bloqueadas pela trava física de diretório."
            ),
            "proposals": [],
            "blocked": bloqueios,
            "retries_503": retries_503,
        }

    def enviar_mensagem(self, payload: ChatRequest) -> dict[str, Any]:
        mensagem = (payload.message or "").strip()
        lista_anexos: list[ImagemAnexo] = []
        if payload.image is not None:
            lista_anexos.append(payload.image)
        if payload.images:
            lista_anexos.extend(payload.images)

        if not mensagem and not lista_anexos:
            raise HTTPException(
                status_code=400,
                detail="Envie uma mensagem de texto ou anexe uma imagem.",
            )

        imagens_decodificadas: list[tuple[bytes, str]] = []
        total_bytes = 0
        for anexo in lista_anexos:
            raw, mime = _decodificar_imagem(anexo)
            total_bytes += len(raw)
            if total_bytes > MAX_IMAGE_BYTES:
                limite_mb = MAX_IMAGE_BYTES // (1024 * 1024)
                raise HTTPException(
                    status_code=413,
                    detail=f"Total de imagens anexadas excede o limite máximo de {limite_mb} MB.",
                )
            imagens_decodificadas.append((raw, mime))

        conv_id = payload.conversation_id
        with self._lock:
            conv = self._garantir_conversa_sem_lock(conv_id)
            if conv.turno_pendente is not None:
                raise HTTPException(
                    status_code=409,
                    detail="Há uma proposta de arquivo aguardando sua decisão (Aprovar, Editar ou Cancelar).",
                )

            chat = self._garantir_chat_sem_lock(conv_id)
            partes: list[Any] = []
            if mensagem:
                partes.append(types.Part(text=mensagem))
            for raw, mime in imagens_decodificadas:
                partes.append(types.Part.from_bytes(data=raw, mime_type=mime))

            return self._executar_turno_modelo_sem_lock(conv_id, chat, partes)

    def _localizar_turno_proposta_sem_lock(
        self, proposta_id: str
    ) -> tuple[str, ConversaSessao, TurnoFerramentasPendente, PropostaPendente]:
        for conv_id, conv in self._conversas.items():
            turno = conv.turno_pendente
            if turno is not None and proposta_id in turno.propostas:
                return conv_id, conv, turno, turno.propostas[proposta_id]
        raise HTTPException(
            status_code=404,
            detail="Proposta não encontrada ou já finalizada.",
        )

    def decidir_proposta(
        self,
        proposta_id: str,
        payload: DecisaoPropostaRequest,
    ) -> dict[str, Any]:
        with self._lock:
            conv_id, conv, turno, proposta = self._localizar_turno_proposta_sem_lock(
                proposta_id
            )
            decisao = payload.decisao

            if proposta.tool_response is None:
                if decisao == "aprovar":
                    conteudo_final = (
                        payload.conteudo_editado
                        if payload.conteudo_editado is not None
                        else proposta.conteudo
                    )
                    try:
                        resultado = gravar_arquivo_aprovado(
                            caminho_relativo=proposta.caminho_relativo,
                            conteudo=conteudo_final,
                        )
                    except ValueError as erro:
                        proposta.status = "bloqueado"
                        proposta.mensagem_resultado = str(erro)
                        proposta.tool_response = {
                            "status": "bloqueado",
                            "mensagem": str(erro),
                        }
                    else:
                        proposta.conteudo = conteudo_final
                        proposta.status = "gravado"
                        proposta.caminho = resultado["caminho"]
                        proposta.mensagem_resultado = resultado["mensagem"]
                        if proposta.conteudo_anterior is not None:
                            self._backups_gravados[proposta.id] = (
                                proposta.caminho_relativo,
                                proposta.conteudo_anterior,
                            )
                        proposta.tool_response = resultado

                elif decisao == "editar":
                    ajuste = (payload.ajuste or "").strip()
                    if not ajuste:
                        raise HTTPException(
                            status_code=400,
                            detail="Descreva o ajuste desejado antes de enviar para edição.",
                        )
                    proposta.status = "editar"
                    proposta.ajuste = ajuste
                    proposta.mensagem_resultado = (
                        "Gravação não realizada. Ajuste enviado ao Griot para revisão."
                    )
                    proposta.tool_response = {
                        "status": "editar",
                        "caminho": proposta.caminho,
                        "ajuste": ajuste,
                        "mensagem": (
                            f"O operador pediu o seguinte ajuste antes de gravar {proposta.caminho}: {ajuste}. "
                            "Revise o conteúdo e proponha novamente com propor_e_gravar_arquivo."
                        ),
                    }

                else:  # cancelar
                    proposta.status = "cancelado"
                    proposta.mensagem_resultado = (
                        "Gravação cancelada pelo operador. Nenhum arquivo foi alterado."
                    )
                    proposta.tool_response = {
                        "status": "cancelado",
                        "caminho": proposta.caminho,
                        "mensagem": "Gravação cancelada pelo operador. Nenhum arquivo foi alterado.",
                    }

            if not turno.todas_decididas():
                return {
                    "proposal": proposta.to_dict(),
                    "pending_remaining": turno.pendentes_restantes(),
                    "reply": "",
                    "proposals": [],
                    "blocked": [],
                    "retries_503": 0,
                }

            chat = self._garantir_chat_sem_lock(conv_id)
            partes_resposta = turno.montar_partes_resposta()
            resultado_modelo = self._executar_turno_modelo_sem_lock(
                conv_id, chat, partes_resposta
            )

            return {
                "proposal": proposta.to_dict(),
                "pending_remaining": (
                    conv.turno_pendente.pendentes_restantes()
                    if conv.turno_pendente is not None
                    else 0
                ),
                **resultado_modelo,
            }

    def desfazer_proposta(self, proposta_id: str) -> dict[str, Any]:
        with self._lock:
            backup = self._backups_gravados.get(proposta_id)
            if backup is None:
                raise HTTPException(
                    status_code=404,
                    detail="Não há backup da versão anterior disponível para desfazer nesta sessão.",
                )
            caminho_relativo, conteudo_anterior = backup
            try:
                resultado = gravar_arquivo_aprovado(
                    caminho_relativo=caminho_relativo,
                    conteudo=conteudo_anterior,
                )
            except ValueError as erro:
                raise HTTPException(status_code=403, detail=str(erro)) from erro
            self._backups_gravados.pop(proposta_id, None)
            return {
                "status": "desfeito",
                "caminho": resultado["caminho"],
                "mensagem": f"Versão anterior restaurada em {resultado['caminho']}.",
            }


def criar_app(diretorio_alvo: str | None = None) -> FastAPI:
    sessao = GriotWebSession(diretorio_alvo=diretorio_alvo)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            yield
        finally:
            sessao.fechar()

    app = FastAPI(
        title="Griot — Interface Web Local",
        description="Interface web local supervisionada (human-in-the-loop) do Griot.",
        lifespan=lifespan,
    )
    app.state.sessao = sessao

    @app.get("/", include_in_schema=False)
    def servir_index():
        if not INDEX_HTML_PATH.is_file():
            raise HTTPException(
                status_code=404,
                detail="Arquivo src/griot/static/index.html não encontrado.",
            )
        return FileResponse(INDEX_HTML_PATH, media_type="text/html; charset=utf-8")

    @app.get("/assets/griot-logo.png", include_in_schema=False)
    def servir_logo():
        if not LOGO_PATH.is_file():
            raise HTTPException(
                status_code=404,
                detail="Logo local não encontrado.",
            )
        return FileResponse(
            LOGO_PATH,
            media_type="image/png",
            headers={"Cache-Control": "no-cache"},
        )

    @app.get("/api/status")
    def api_status():
        return JSONResponse(sessao.obter_status())

    @app.get("/api/pasta")
    def api_pasta():
        return JSONResponse(sessao.listar_arquivos_pasta())

    @app.get("/api/pasta/arquivo")
    def api_pasta_arquivo(caminho: str = Query(..., min_length=1)):
        return JSONResponse(sessao.ler_arquivo_pasta(caminho))

    @app.get("/api/ideia")
    def api_ideia_ler():
        return JSONResponse(sessao.ler_ideia())

    @app.put("/api/ideia")
    def api_ideia_salvar(payload: SalvarIdeiaRequest):
        resultado = sessao.salvar_ideia(payload)
        if isinstance(resultado, JSONResponse):
            return resultado
        return JSONResponse(resultado)

    @app.post("/api/reset")
    def api_reset():
        return JSONResponse(sessao.resetar())

    @app.delete("/api/conversations/{conversation_id}")
    def api_apagar_conversa(conversation_id: str):
        return JSONResponse(sessao.apagar_conversa(conversation_id))

    @app.post("/api/chat")
    def api_chat(payload: ChatRequest):
        return JSONResponse(sessao.enviar_mensagem(payload))

    @app.post("/api/proposals/{proposta_id}/decide")
    def api_decidir_proposta(proposta_id: str, payload: DecisaoPropostaRequest):
        return JSONResponse(sessao.decidir_proposta(proposta_id, payload))

    @app.post("/api/proposals/{proposta_id}/undo")
    def api_desfazer_proposta(proposta_id: str):
        return JSONResponse(sessao.desfazer_proposta(proposta_id))

    return app


def criar_parser_web() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="griot-web",
        description="Griot Web — interface web local supervisionada (human-in-the-loop).",
    )
    parser.add_argument(
        "--dir",
        dest="diretorio_alvo",
        default=None,
        help=(
            "Diretório alvo permitido para escrita "
            f"(fallback: variável de ambiente GRIOT_DIR; padrão: {DIR_PADRAO})."
        ),
    )
    parser.add_argument(
        "--host",
        default=HOST_PADRAO,
        help=f"Host do servidor web local (padrão: {HOST_PADRAO}).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=PORTA_PADRAO,
        help=f"Porta do servidor web local (padrão: {PORTA_PADRAO}).",
    )
    return parser


def executar_web(
    diretorio_alvo: str | None = None,
    host: str = HOST_PADRAO,
    port: int = PORTA_PADRAO,
) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(errors="replace")

    try:
        import uvicorn
    except ModuleNotFoundError:
        print(
            "Dependência 'uvicorn' ausente. Instale com: pip install -r requirements.txt",
            file=sys.stderr,
        )
        return 1

    try:
        web_app = criar_app(diretorio_alvo=diretorio_alvo)
    except ValueError as erro:
        print(f"Erro ao iniciar o Griot Web: {erro}", file=sys.stderr)
        return 1

    status = web_app.state.sessao.obter_status()
    print(f"Griot Web | URL: http://{host}:{port}")
    print(f"Modelo: {status['modelo']} | Pasta segura: {status['pasta_segura']['exibicao']}")
    uvicorn.run(web_app, host=host, port=port)
    return 0


def main(argv: list[str] | None = None) -> int:
    args = criar_parser_web().parse_args(argv)
    return executar_web(
        diretorio_alvo=args.diretorio_alvo,
        host=args.host,
        port=args.port,
    )


if __name__ == "__main__":
    raise SystemExit(main())
