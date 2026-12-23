import argparse
from collections.abc import Callable
import os
import sys
import time
from typing import Any

from dotenv import load_dotenv
from google import genai
from google.genai import types

from .contexto import carregar_contexto, montar_system_instruction, raiz_projeto
from .ferramentas import (
    DIR_PADRAO,
    configurar_diretorio_permitido,
    propor_e_gravar_arquivo,
)

MODELO_PADRAO = "gemini-3.5-flash-lite"
COMANDOS_SAIDA = {"sair", "exit", "quit"}
ESPERAS_RETRY_503 = (1, 2, 4)


def criar_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="griot",
        description="Griot CLI — agente de engenharia supervisionado (human-in-the-loop).",
    )
    parser.add_argument(
        "--dir",
        dest="diretorio_alvo",
        default=None,
        help=(
            "Diretório alvo configurado para o CLI "
            f"(fallback: variável de ambiente GRIOT_DIR; padrão: {DIR_PADRAO})."
        ),
    )
    parser.add_argument(
        "--web",
        action="store_true",
        help="Inicia a interface web local do Grioti em 127.0.0.1:8000.",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Host do servidor web local quando --web é utilizado (padrão: 127.0.0.1).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8000,
        help="Porta do servidor web local quando --web é utilizado (padrão: 8000).",
    )
    return parser


def resolver_dir_configurado(dir_cli: str | None) -> str:
    valor = (dir_cli or os.getenv("GRIOT_DIR") or DIR_PADRAO).strip()
    return valor or DIR_PADRAO


def carregar_config() -> tuple[str, str]:
    load_dotenv(raiz_projeto() / ".env")

    api_key = (
        os.getenv("LLM_API_KEY")
        or os.getenv("GEMINI_API_KEY")
        or os.getenv("GOOGLE_API_KEY")
        or ""
    ).strip()

    if not api_key or api_key == "coloque_sua_chave_aqui":
        raise RuntimeError(
            "Chave de API ausente. Defina LLM_API_KEY no arquivo .env na raiz do projeto."
        )

    modelo = (os.getenv("LLM_MODEL") or MODELO_PADRAO).strip()
    return api_key, modelo


def criar_chat(client: genai.Client, modelo: str, system_instruction: str):
    return client.chats.create(
        model=modelo,
        config=types.GenerateContentConfig(
            system_instruction=system_instruction,
            tools=[propor_e_gravar_arquivo],
        ),
    )


def _eh_erro_503(erro: Exception) -> bool:
    if getattr(erro, "code", None) == 503:
        return True
    texto = str(erro).upper()
    return "503" in texto and "UNAVAILABLE" in texto


def enviar_com_retry(
    chat,
    mensagem: Any,
    on_retry: Callable[[int, int, int], None] | None = None,
):
    for tentativa, espera in enumerate((*ESPERAS_RETRY_503, None), start=1):
        try:
            return chat.send_message(mensagem)
        except Exception as erro:
            if not _eh_erro_503(erro) or espera is None:
                raise
            if on_retry is not None:
                on_retry(tentativa, len(ESPERAS_RETRY_503), espera)
            else:
                print(
                    f"\n[Aviso] API temporariamente indisponível (503). "
                    f"Retentativa {tentativa}/{len(ESPERAS_RETRY_503)} em {espera}s...",
                    file=sys.stderr,
                    flush=True,
                )
            time.sleep(espera)


def executar_cli(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(errors="replace")

    args = criar_parser().parse_args(argv)

    if args.web:
        try:
            from .web import executar_web
        except ModuleNotFoundError as erro:
            print(
                f"Dependência ausente para o modo web ({erro.name}). "
                "Instale as dependências com: pip install -r requirements.txt",
                file=sys.stderr,
            )
            return 1
        return executar_web(
            diretorio_alvo=args.diretorio_alvo,
            host=args.host,
            port=args.port,
        )

    try:
        agent_txt, ideia_txt = carregar_contexto()
        api_key, modelo = carregar_config()
        diretorio_alvo = resolver_dir_configurado(args.diretorio_alvo)
        pasta_ativa = configurar_diretorio_permitido(diretorio_alvo)
        raiz = raiz_projeto().resolve()
        dir_exibicao = (
            f"{pasta_ativa.relative_to(raiz).as_posix()}/"
            if pasta_ativa.is_relative_to(raiz)
            else pasta_ativa.as_posix()
        )
        system_instruction = montar_system_instruction(
            agent_txt, ideia_txt, diretorio_alvo=dir_exibicao
        )
        client = genai.Client(api_key=api_key)
        chat = criar_chat(client, modelo, system_instruction)
    except (FileNotFoundError, RuntimeError, ValueError) as erro:
        print(f"Erro ao iniciar o Griot: {erro}", file=sys.stderr)
        return 1

    print(f"Griot CLI | Modelo: {modelo} | Raiz: {raiz_projeto()}")
    print(f"Escrita supervisionada ativa somente em: {dir_exibicao}")
    print("Digite sua mensagem ou 'sair' para encerrar.")

    try:
        while True:
            try:
                mensagem = input("\nVocê> ").strip()
            except (KeyboardInterrupt, EOFError):
                print("\nEncerrando Griot.")
                break

            if not mensagem:
                continue

            if mensagem.lower() in COMANDOS_SAIDA:
                print("Encerrando Griot.")
                break

            try:
                resposta = enviar_com_retry(chat, mensagem)
            except Exception as erro:
                print(f"\n[Erro na chamada ao modelo] {erro}", file=sys.stderr)
                continue

            texto = (resposta.text or "").strip() or "(sem resposta em texto)"
            print(f"\nGriot>\n{texto}")
    finally:
        if hasattr(client, "close"):
            client.close()

    return 0


if __name__ == "__main__":
    raise SystemExit(executar_cli())
