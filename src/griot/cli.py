import argparse
from collections.abc import Callable
import hashlib
import os
from pathlib import Path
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
    pasta_permitida,
    propor_e_gravar_arquivo,
)

MODELO_PADRAO = "gemini-3.5-flash-lite"
COMANDOS_SAIDA = {"sair", "exit", "quit"}
COMANDOS_STATUS = {"/status", "status"}
COMANDOS_AJUDA = {"/ajuda", "/?", "ajuda"}
COMANDOS_PASTA = {"/pasta"}
COMANDOS_IDEIA = {"/ideia"}
COMANDOS_MODELO = {"/modelo"}
COMANDOS_LIMPAR = {"/limpar"}
ESPERAS_RETRY_503 = (1, 2, 4)

# Paleta Cerâmica e Mata do Griot
COR_TERRACOTA = "#9E472A"
COR_ARGILA = "#D9B89C"
COR_OLIVA = "#556343"
COR_MUSGO = "#283324"
COR_OFFWHITE = "#F6F2EA"

AUTORIA_BANNER = "Criado por Rodrigo Mateus"

# Wordmark geométrico compacto (3 linhas) para GRIOT, sem arte figurativa
_BANNER_UNICODE = (
    "  ┏━━━   ┏━━━┓  ━┳━  ┏━━━┓  ━━┳━━",
    "  ┃ ━━┓  ┣━━┳┛   ┃   ┃   ┃    ┃  ",
    "  ┗━━━┛  ╹  ┗━  ━┻━  ┗━━━┛    ╹  ",
)

_BANNER_ASCII = (
    "   ____  ____   ___   ___  _____",
    "  / ___||  _ \\ |_ _| / _ \\|_   _|",
    "  | |  _| |_) | | | | | | | | |",
    "  \\____||_| \\_\\|___| \\___/  |_|",
)


class _RetryInterrompido(Exception):
    """Sinaliza que o operador optou por parar as retentativas de 503."""


def _habilitar_ansi_windows() -> None:
    if os.name != "nt":
        return
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
        modo = ctypes.c_uint32()
        if kernel32.GetConsoleMode(handle, ctypes.byref(modo)):
            kernel32.SetConsoleMode(handle, modo.value | 0x0004)
    except Exception:
        pass


def _eh_term_dumb() -> bool:
    return (os.getenv("TERM") or "").strip().lower() == "dumb"


def _suporta_cor() -> bool:
    if os.getenv("NO_COLOR") is not None or _eh_term_dumb():
        return False
    return bool(getattr(sys.stdout, "isatty", lambda: False)())


def _suporta_unicode() -> bool:
    if _eh_term_dumb():
        return False
    enc = (getattr(sys.stdout, "encoding", None) or "").lower()
    return "utf" in enc


def _fg(hex_cor: str, negrito: bool = False) -> str:
    h = hex_cor.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    prefixo = "1;" if negrito else ""
    return f"\x1b[{prefixo}38;2;{r};{g};{b}m"


def _formatar_bytes(tamanho: int) -> str:
    if tamanho < 1024:
        return f"{tamanho} B"
    if tamanho < 1024 * 1024:
        return f"{tamanho / 1024:.1f} KB"
    return f"{tamanho / (1024 * 1024):.2f} MB"


def _origem_chave_api() -> str:
    for nome in ("LLM_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY"):
        valor = (os.getenv(nome) or "").strip()
        if valor and valor != "coloque_sua_chave_aqui":
            return nome
    return ""


def _listar_pasta_segura() -> tuple[str, list[dict[str, Any]]]:
    base = pasta_permitida()
    raiz = raiz_projeto().resolve()
    rotulo = (
        f"{base.relative_to(raiz).as_posix()}/"
        if base.is_relative_to(raiz)
        else base.as_posix()
    )
    itens: list[dict[str, Any]] = []
    if not (base.exists() and base.is_dir()):
        return rotulo, itens

    encontrados: list[Path] = []
    for arq in base.rglob("*"):
        if not arq.is_file():
            continue
        try:
            resolvido = arq.resolve()
        except OSError:
            continue
        if not resolvido.is_relative_to(base):
            continue
        encontrados.append(arq)

    encontrados.sort(key=lambda p: p.relative_to(base).as_posix().lower())

    for arq in encontrados[:100]:
        rel = arq.relative_to(base).as_posix()
        try:
            stat = arq.stat()
        except OSError:
            continue
        linhas: int | None = None
        if stat.st_size <= 512 * 1024:
            try:
                texto = arq.read_text(encoding="utf-8")
                linhas = len(texto.splitlines()) if texto else 0
            except UnicodeDecodeError:
                linhas = None
        itens.append({"nome": rel, "tamanho": stat.st_size, "linhas": linhas})

    return rotulo, itens


def _inspecionar_ideia() -> dict[str, Any]:
    caminho = raiz_projeto().resolve() / "IDEIA.md"
    if not caminho.is_file():
        return {"presente": False, "caminho": "IDEIA.md"}

    raw = caminho.read_bytes()
    texto = raw.decode("utf-8", errors="replace")
    hash_curto = hashlib.sha256(raw).hexdigest()[:12]
    linhas = texto.splitlines()
    nao_vazias = [l.strip() for l in linhas if l.strip()]
    resumo_linhas = nao_vazias[:3]
    resumo = " | ".join(
        (l[:78] + "...") if len(l) > 80 else l for l in resumo_linhas
    ) or "(vazio)"

    return {
        "presente": True,
        "caminho": "IDEIA.md",
        "caracteres": len(texto),
        "bytes": len(raw),
        "linhas": len(linhas),
        "hash_curto": hash_curto,
        "resumo": resumo,
    }


class _TerminalUI:
    """Renderização limpa estilo Antigravity com a paleta do Griot (Rich opcional + fallback ANSI/ASCII)."""

    def __init__(self) -> None:
        _habilitar_ansi_windows()
        self._cor = _suporta_cor()
        self._unicode = _suporta_unicode()
        self._rich_console = None
        self._rich_mod = None
        if self._cor and self._unicode:
            try:
                from rich.console import Console
                from rich.markdown import Markdown
                from rich.panel import Panel
                from rich.rule import Rule
                from rich.table import Table
                from rich.text import Text

                self._rich_console = Console(highlight=False)
                self._rich_mod = {
                    "Markdown": Markdown,
                    "Panel": Panel,
                    "Rule": Rule,
                    "Table": Table,
                    "Text": Text,
                }
            except ModuleNotFoundError:
                self._rich_console = None

    def _estilo(self, texto: str, cor: str, negrito: bool = False) -> str:
        if not self._cor:
            return texto
        return f"{_fg(cor, negrito=negrito)}{texto}\x1b[0m"

    def banner_inicial(self) -> None:
        """Renderiza o wordmark geométrico GRIOT e a autoria apenas na abertura da sessão."""
        cores_linhas = (COR_ARGILA, COR_TERRACOTA, COR_OLIVA)
        if self._rich_console and self._rich_mod:
            Text = self._rich_mod["Text"]
            self._rich_console.print()
            for idx, linha_txt in enumerate(_BANNER_UNICODE):
                self._rich_console.print(Text(linha_txt, style=f"bold {cores_linhas[idx]}"))
            self._rich_console.print(f"  [{COR_OFFWHITE}]{AUTORIA_BANNER}[/]")
            return

        print()
        if self._unicode and self._cor:
            for idx, linha_txt in enumerate(_BANNER_UNICODE):
                print(self._estilo(linha_txt, cores_linhas[idx], negrito=True))
            print("  " + self._estilo(AUTORIA_BANNER, COR_OFFWHITE))
            return

        for linha_txt in _BANNER_ASCII:
            print(linha_txt)
        print(f"  {AUTORIA_BANNER}")

    def cabecalho(self, modelo: str, dir_exibicao: str, modo: str = "Terminal · [A]/[E]/[C]") -> None:
        if self._rich_console and self._rich_mod:
            Table = self._rich_mod["Table"]
            Panel = self._rich_mod["Panel"]
            Text = self._rich_mod["Text"]

            titulo = Text()
            titulo.append("◆ Sessão Griot ", style=f"bold {COR_ARGILA}")
            titulo.append("· Human-in-the-loop", style=COR_OFFWHITE)

            grade = Table.grid(padding=(0, 2))
            grade.add_column(style=COR_ARGILA, no_wrap=True)
            grade.add_column(style=COR_OFFWHITE)
            grade.add_row("Modelo", modelo)
            grade.add_row("Pasta segura", f"{dir_exibicao} (trava física ativa)")
            grade.add_row("Modo", modo)

            painel = Panel(
                grade,
                title=titulo,
                title_align="left",
                subtitle=f"[{COR_ARGILA}]/ajuda · /status · /pasta · /ideia · /modelo · /limpar · sair[/]",
                subtitle_align="right",
                border_style=COR_OLIVA,
                padding=(0, 2),
            )
            self._rich_console.print()
            self._rich_console.print(painel)
            return

        if self._unicode:
            largura = 70
            topo = f"╭─ ◆ Sessão Griot · Human-in-the-loop {'─' * (largura - 39)}╮"
            rodape = f"╰{'─' * (largura - 2)}╯"
            borda = "│ "
        else:
            largura = 70
            topo = f"+- Griot · Human-in-the-loop {'-' * (largura - 30)}+"
            rodape = f"+{'-' * (largura - 2)}+"
            borda = "| "

        print()
        print(self._estilo(topo, COR_OLIVA))
        print(
            self._estilo(borda, COR_OLIVA)
            + self._estilo("Modelo       ", COR_ARGILA, negrito=True)
            + self._estilo(modelo, COR_OFFWHITE)
        )
        print(
            self._estilo(borda, COR_OLIVA)
            + self._estilo("Pasta segura ", COR_ARGILA, negrito=True)
            + self._estilo(f"{dir_exibicao} ", COR_OFFWHITE)
            + self._estilo("(trava física ativa)", COR_OLIVA)
        )
        print(
            self._estilo(borda, COR_OLIVA)
            + self._estilo("Modo         ", COR_ARGILA, negrito=True)
            + self._estilo(modo, COR_OFFWHITE)
        )
        print(self._estilo(rodape, COR_OLIVA))
        print(
            self._estilo(
                "  Comandos: /ajuda  /status  /pasta  /ideia  /modelo  /limpar  sair",
                COR_ARGILA,
            )
        )

    def bloco_tabela(self, titulo: str, linhas: list[tuple[str, str]]) -> None:
        if self._rich_console and self._rich_mod:
            Table = self._rich_mod["Table"]
            Panel = self._rich_mod["Panel"]
            grade = Table.grid(padding=(0, 2))
            grade.add_column(style=f"bold {COR_ARGILA}", no_wrap=True)
            grade.add_column(style=COR_OFFWHITE)
            for chave, valor in linhas:
                grade.add_row(chave, valor)
            self._rich_console.print()
            self._rich_console.print(
                Panel(
                    grade,
                    title=f"[bold {COR_ARGILA}]{titulo}[/]",
                    title_align="left",
                    border_style=COR_OLIVA,
                    padding=(0, 2),
                )
            )
            return

        sep = "─" if self._unicode else "-"
        marca = "◆" if self._unicode else "*"
        print()
        print(
            self._estilo(f"{marca} {titulo} ", COR_ARGILA, negrito=True)
            + self._estilo(sep * max(8, 56 - len(titulo)), COR_OLIVA)
        )
        largura_chave = max((len(k) for k, _ in linhas), default=10)
        for chave, valor in linhas:
            print(
                "  "
                + self._estilo(chave.ljust(largura_chave + 2), COR_ARGILA, negrito=True)
                + self._estilo(valor, COR_OFFWHITE)
            )

    def mostrar_ajuda(self) -> None:
        self.bloco_tabela(
            "Comandos da sessão",
            [
                ("/ajuda, /?", "Lista os comandos disponíveis no terminal"),
                ("/status", "Exibe modelo, pasta segura e modo ativo"),
                ("/pasta", "Lista arquivos somente-leitura na pasta segura ativa"),
                ("/ideia", "Mostra resumo, tamanho e hash curto de IDEIA.md"),
                ("/modelo", "Exibe modelo ativo, status da API e política de retry 503"),
                ("/limpar", "Limpa a tela preservando o contexto da conversa"),
                ("sair, exit", "Encerra a sessão do Griot"),
            ],
        )

    def mostrar_pasta(self) -> None:
        rotulo, itens = _listar_pasta_segura()
        if not itens:
            self.bloco_tabela(
                f"Pasta segura · {rotulo}",
                [("Estado", "Nenhum arquivo encontrado (somente leitura)")],
            )
            return

        linhas: list[tuple[str, str]] = []
        for item in itens:
            info = (
                f"{item['linhas']} linha(s) · {_formatar_bytes(item['tamanho'])}"
                if item["linhas"] is not None
                else f"binário · {_formatar_bytes(item['tamanho'])}"
            )
            linhas.append((item["nome"], info))
        self.bloco_tabela(f"Pasta segura · {rotulo} ({len(itens)} arquivo(s))", linhas)

    def mostrar_ideia(self) -> None:
        meta = _inspecionar_ideia()
        if not meta["presente"]:
            self.bloco_tabela(
                "IDEIA.md",
                [("Status", "Ausente na raiz do repositório (copie IDEIA.example.md)")],
            )
            return

        self.bloco_tabela(
            "IDEIA.md",
            [
                ("Tamanho", f"{meta['caracteres']} caracteres · {_formatar_bytes(meta['bytes'])} · {meta['linhas']} linha(s)"),
                ("Hash (SHA-256)", meta["hash_curto"]),
                ("Resumo", meta["resumo"]),
            ],
        )

    def mostrar_modelo(self, modelo: str) -> None:
        origem = _origem_chave_api()
        status_api = f"Configurada ({origem})" if origem else "Chave ausente no .env"
        esperas = ", ".join(f"{s}s" for s in ESPERAS_RETRY_503)
        self.bloco_tabela(
            "Modelo e API",
            [
                ("Modelo ativo", modelo),
                ("Chave / API", status_api),
                (
                    "Retry 503",
                    f"{len(ESPERAS_RETRY_503)} tentativas automáticas ({esperas}) + [T] Tentar agora / [P] Parar",
                ),
            ],
        )

    def limpar_tela(self) -> None:
        if self._rich_console:
            self._rich_console.clear()
        elif self._cor:
            sys.stdout.write("\x1b[2J\x1b[H")
            sys.stdout.flush()
        elif not _eh_term_dumb() and getattr(sys.stdout, "isatty", lambda: False)():
            os.system("cls" if os.name == "nt" else "clear")
        else:
            print("\n" + "-" * 60)
        self.status("Tela limpa. Contexto da conversa mantido.")

    def prompt_usuario(self) -> str:
        if self._cor and self._unicode:
            etiqueta = f"\n{_fg(COR_TERRACOTA, negrito=True)}›{_fg(COR_ARGILA, negrito=True)} Você\x1b[0m "
        else:
            etiqueta = "\n> Você: "
        return input(etiqueta).strip()

    def resposta(self, texto: str) -> None:
        conteudo = (texto or "").strip() or "(sem resposta em texto)"
        if self._rich_console and self._rich_mod:
            Rule = self._rich_mod["Rule"]
            Markdown = self._rich_mod["Markdown"]
            self._rich_console.print()
            self._rich_console.print(
                Rule(
                    title=f"[bold {COR_ARGILA}]◆ Griot[/]",
                    align="left",
                    style=COR_OLIVA,
                )
            )
            self._rich_console.print(Markdown(conteudo))
            return

        sep = "─" if self._unicode else "-"
        marca = "◆" if self._unicode else "*"
        print()
        print(
            self._estilo(f"{marca} Griot ", COR_ARGILA, negrito=True)
            + self._estilo(sep * 56, COR_OLIVA)
        )
        print(conteudo)

    def aviso_503(self, tentativa: int, total: int, espera: int, interativo: bool) -> None:
        dica = "  [T/Enter] Tentar agora  |  [P] Parar" if interativo else ""
        if self._rich_console:
            self._rich_console.print(
                f"\n[bold {COR_TERRACOTA}]▲ 503 UNAVAILABLE[/] "
                f"[{COR_OFFWHITE}]API sobrecarregada — tentativa {tentativa}/{total} em {espera}s.[/]"
                f"[{COR_ARGILA}]{dica}[/]"
            )
            return

        simbolo = "▲" if self._unicode else "!"
        msg = (
            f"\n{self._estilo(f'{simbolo} 503 UNAVAILABLE', COR_TERRACOTA, negrito=True)} "
            f"API sobrecarregada — tentativa {tentativa}/{total} em {espera}s."
            f"{self._estilo(dica, COR_ARGILA)}"
        )
        print(msg, file=sys.stderr, flush=True)

    def status(self, mensagem: str) -> None:
        if self._rich_console:
            self._rich_console.print(f"[{COR_OLIVA}]●[/] [{COR_OFFWHITE}]{mensagem}[/]")
            return
        simbolo = "●" if self._unicode else "*"
        print(f"{self._estilo(simbolo, COR_OLIVA)} {mensagem}")

    def erro(self, mensagem: str) -> None:
        if self._rich_console:
            self._rich_console.print(
                f"\n[bold {COR_TERRACOTA}]✖ Erro[/] [{COR_OFFWHITE}]{mensagem}[/]"
            )
            return
        simbolo = "✖" if self._unicode else "X"
        print(
            f"\n{self._estilo(f'{simbolo} Erro', COR_TERRACOTA, negrito=True)} {mensagem}",
            file=sys.stderr,
            flush=True,
        )


def _aguardar_com_atalho_503(segundos: int) -> str:
    """Aguarda `segundos` permitindo atalho imediato: retorna 'agora', 'parar' ou 'timeout'."""
    if not getattr(sys.stdin, "isatty", lambda: False)():
        time.sleep(segundos)
        return "timeout"

    fim = time.monotonic() + segundos

    if os.name == "nt":
        try:
            import msvcrt

            while time.monotonic() < fim:
                if msvcrt.kbhit():
                    tecla = msvcrt.getwch()
                    if tecla in ("\x03", "\x1b", "p", "P"):
                        return "parar"
                    if tecla in ("\r", "\n", "t", "T"):
                        return "agora"
                time.sleep(0.05)
            return "timeout"
        except Exception:
            time.sleep(segundos)
            return "timeout"

    try:
        import select

        while True:
            restante = fim - time.monotonic()
            if restante <= 0:
                return "timeout"
            prontos, _, _ = select.select([sys.stdin], [], [], min(0.1, restante))
            if prontos:
                linha = sys.stdin.readline().strip().lower()
                if linha in {"p", "parar"}:
                    return "parar"
                return "agora"
    except Exception:
        time.sleep(segundos)
        return "timeout"


def _perguntar_acao_pos_503() -> str:
    while True:
        try:
            escolha = input("[T] Tentar agora | [P] Parar > ").strip().lower()
        except (KeyboardInterrupt, EOFError):
            print()
            return "parar"
        if escolha in {"", "t", "tentar", "tentar agora"}:
            return "agora"
        if escolha in {"p", "parar", "sair", "c", "cancelar"}:
            return "parar"
        print("Opção inválida. Digite T para tentar agora ou P para parar.")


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
        help="Inicia a interface web local do Griot em 127.0.0.1:8000.",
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
    interativo: bool = False,
    ui: _TerminalUI | None = None,
):
    while True:
        for tentativa, espera in enumerate((*ESPERAS_RETRY_503, None), start=1):
            try:
                return chat.send_message(mensagem)
            except Exception as erro:
                if not _eh_erro_503(erro):
                    raise
                if espera is None:
                    if not interativo:
                        raise
                    if ui is not None:
                        ui.erro("API ainda indisponível (503 UNAVAILABLE). Sua mensagem foi preservada.")
                    acao = _perguntar_acao_pos_503()
                    if acao == "parar":
                        raise _RetryInterrompido() from erro
                    break
                if on_retry is not None:
                    on_retry(tentativa, len(ESPERAS_RETRY_503), espera)
                elif ui is not None:
                    ui.aviso_503(tentativa, len(ESPERAS_RETRY_503), espera, interativo=interativo)
                else:
                    print(
                        f"\n[Aviso] API temporariamente indisponível (503). "
                        f"Retentativa {tentativa}/{len(ESPERAS_RETRY_503)} em {espera}s...",
                        file=sys.stderr,
                        flush=True,
                    )

                if interativo:
                    acao_espera = _aguardar_com_atalho_503(espera)
                    if acao_espera == "parar":
                        raise _RetryInterrompido() from erro
                else:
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

    ui = _TerminalUI()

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
        ui.erro(f"Erro ao iniciar o Griot: {erro}")
        return 1

    ui.banner_inicial()
    ui.cabecalho(modelo=modelo, dir_exibicao=dir_exibicao, modo="Terminal · [A]/[E]/[C]")

    try:
        while True:
            try:
                mensagem = ui.prompt_usuario()
            except (KeyboardInterrupt, EOFError):
                print()
                ui.status("Encerrando Griot.")
                break

            if not mensagem:
                continue

            cmd = mensagem.lower()
            if cmd in COMANDOS_SAIDA:
                ui.status("Encerrando Griot.")
                break

            if cmd in COMANDOS_AJUDA:
                ui.mostrar_ajuda()
                continue

            if cmd in COMANDOS_STATUS:
                ui.cabecalho(
                    modelo=modelo,
                    dir_exibicao=dir_exibicao,
                    modo="Terminal · [A]/[E]/[C]",
                )
                continue

            if cmd in COMANDOS_PASTA:
                ui.mostrar_pasta()
                continue

            if cmd in COMANDOS_IDEIA:
                ui.mostrar_ideia()
                continue

            if cmd in COMANDOS_MODELO:
                ui.mostrar_modelo(modelo)
                continue

            if cmd in COMANDOS_LIMPAR:
                ui.limpar_tela()
                continue

            try:
                resposta = enviar_com_retry(
                    chat,
                    mensagem,
                    interativo=True,
                    ui=ui,
                )
            except _RetryInterrompido:
                ui.status("Tentativas 503 interrompidas pelo operador.")
                continue
            except Exception as erro:
                ui.erro(f"Falha na chamada ao modelo: {erro}")
                continue

            ui.resposta(resposta.text or "")
    finally:
        if hasattr(client, "close"):
            client.close()

    return 0


if __name__ == "__main__":
    raise SystemExit(executar_cli())
