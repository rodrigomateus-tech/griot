import os
from pathlib import Path, PurePosixPath, PureWindowsPath

from .contexto import raiz_projeto

DIR_PADRAO = "docs/prototipo/"

NOMES_BLOQUEADOS_RAIZ = {
    "src",
    ".env",
    ".env.example",
    ".git",
    ".venv",
    "agent.md",
    "ideia.md",
    "requirements.txt",
}

_DIRETORIO_PERMITIDO_CLI: str | None = None


def _rotulo_pasta(base: Path) -> str:
    raiz = raiz_projeto().resolve()
    if base.is_relative_to(raiz):
        rel = base.relative_to(raiz).as_posix()
        return f"{rel}/" if rel and rel != "." else "./"
    return base.as_posix()


def _validar_pasta_base(diretorio: str) -> Path:
    bruto = (diretorio or "").strip()
    if not bruto or "\x00" in bruto:
        raise ValueError("Diretório permitido inválido ou vazio.")

    raiz = raiz_projeto().resolve()
    candidato = Path(bruto)
    base = candidato.resolve() if candidato.is_absolute() else (raiz / candidato).resolve()

    if base == raiz:
        raise ValueError(
            "Diretório permitido bloqueado: não é permitido usar a raiz do repositório como destino de escrita."
        )

    if base.exists() and not base.is_dir():
        raise ValueError(
            f"Diretório permitido bloqueado: '{bruto}' aponta para um arquivo existente."
        )

    if base.is_relative_to(raiz):
        partes_rel = base.relative_to(raiz).parts
        if partes_rel and partes_rel[0].lower() in NOMES_BLOQUEADOS_RAIZ:
            raise ValueError(
                f"Diretório permitido bloqueado: escrita em '{partes_rel[0]}' não é permitida."
            )

    return base


def configurar_diretorio_permitido(diretorio: str | None) -> Path:
    """Define o diretório permitido de escrita a partir do CLI (--dir) e valida o caminho."""
    global _DIRETORIO_PERMITIDO_CLI
    if diretorio is None or not diretorio.strip():
        _DIRETORIO_PERMITIDO_CLI = None
        return pasta_permitida()

    base = _validar_pasta_base(diretorio)
    _DIRETORIO_PERMITIDO_CLI = diretorio.strip()
    return base


def pasta_permitida(diretorio: str | None = None) -> Path:
    """Resolve o diretório permitido na ordem: argumento explícito -> --dir -> GRIOT_DIR -> docs/prototipo/."""
    bruto = (
        diretorio
        or _DIRETORIO_PERMITIDO_CLI
        or os.getenv("GRIOT_DIR")
        or DIR_PADRAO
    ).strip() or DIR_PADRAO
    return _validar_pasta_base(bruto)


def pasta_prototipo() -> Path:
    return pasta_permitida()


def resolver_caminho_seguro(
    caminho_relativo: str,
    base_dir: Path | str | None = None,
) -> Path:
    """Resolve e valida que o destino final fique estritamente dentro do diretório permitido."""
    base = pasta_permitida(str(base_dir) if base_dir is not None else None)
    rotulo_base = _rotulo_pasta(base)

    bruto = (caminho_relativo or "").strip()
    if not bruto or "\x00" in bruto:
        raise ValueError("Caminho inválido ou vazio.")

    if (
        bruto.startswith(("/", "\\"))
        or Path(bruto).is_absolute()
        or PureWindowsPath(bruto).is_absolute()
        or PurePosixPath(bruto).is_absolute()
    ):
        raise ValueError(
            "Caminho bloqueado: caminhos absolutos não são permitidos. "
            f"Use um caminho relativo dentro de {rotulo_base}."
        )

    normalizado = bruto.replace("\\", "/")
    partes = [parte for parte in normalizado.split("/") if parte not in ("", ".")]

    if not partes:
        raise ValueError(f"Informe um nome de arquivo válido dentro de {rotulo_base}.")

    if any(parte == ".." for parte in partes):
        raise ValueError(
            f"Caminho bloqueado: path traversal ('..') fora de {rotulo_base} não é permitido."
        )

    if any(":" in parte for parte in partes):
        raise ValueError(
            "Caminho bloqueado: prefixos de unidade ou streams não são permitidos."
        )

    primeiro = partes[0].lower()
    if primeiro in NOMES_BLOQUEADOS_RAIZ:
        raise ValueError(
            f"Caminho bloqueado: escrita em '{partes[0]}' não é permitida. "
            f"A escrita é restrita exclusivamente a {rotulo_base}."
        )

    raiz = raiz_projeto().resolve()
    if base.is_relative_to(raiz):
        partes_base = base.relative_to(raiz).parts
        if len(partes) >= len(partes_base) and tuple(
            p.lower() for p in partes[: len(partes_base)]
        ) == tuple(p.lower() for p in partes_base):
            partes = partes[len(partes_base) :]
        elif len(partes_base) >= 2 and primeiro == partes_base[0].lower():
            raise ValueError(
                f"Caminho bloqueado: fora de {rotulo_base}. "
                f"A escrita é restrita exclusivamente a {rotulo_base}."
            )

    if not partes:
        raise ValueError(f"Informe um nome de arquivo dentro de {rotulo_base}.")

    destino = (base / Path(*partes)).resolve()

    if not destino.is_relative_to(base) or destino == base:
        raise ValueError(
            f"Caminho bloqueado: o destino resolvido ficou fora de {rotulo_base}."
        )

    if destino.exists() and destino.is_dir():
        raise ValueError("Caminho bloqueado: o destino aponta para uma pasta existente.")

    return destino


def formatar_previa(conteudo: str, max_linhas: int = 15, max_chars: int = 1000) -> str:
    if not conteudo:
        return "(arquivo vazio)"

    linhas = conteudo.splitlines()
    truncado = len(linhas) > max_linhas
    previa = "\n".join(linhas[:max_linhas])

    if len(previa) > max_chars:
        previa = previa[:max_chars]
        truncado = True

    if truncado:
        previa += "\n... (prévia truncada)"

    return previa


def _formatar_previa(conteudo: str, max_linhas: int = 15, max_chars: int = 1000) -> str:
    return formatar_previa(conteudo, max_linhas=max_linhas, max_chars=max_chars)


def _caminho_exibicao(destino: Path) -> str:
    raiz = raiz_projeto().resolve()
    return (
        destino.relative_to(raiz).as_posix()
        if destino.is_relative_to(raiz)
        else destino.as_posix()
    )


def preparar_proposta_arquivo(
    caminho_relativo: str,
    conteudo: str,
    resumo: str,
    base_dir: Path | str | None = None,
) -> tuple[Path, dict[str, object]]:
    """Valida o caminho na trava física e monta os metadados da proposta sem gravar."""
    destino = resolver_caminho_seguro(caminho_relativo, base_dir=base_dir)
    rel_exibicao = _caminho_exibicao(destino)
    existe = destino.exists()
    acao = "Sobrescrever arquivo existente" if existe else "Criar novo arquivo"
    tamanho_bytes = len(conteudo.encode("utf-8"))
    qtd_linhas = len(conteudo.splitlines()) if conteudo else 0
    previa = formatar_previa(conteudo)

    metadados: dict[str, object] = {
        "caminho_relativo": caminho_relativo,
        "caminho": rel_exibicao,
        "existe": existe,
        "acao": acao,
        "resumo": (resumo or "").strip() or "(sem resumo)",
        "tamanho_chars": len(conteudo),
        "tamanho_bytes": tamanho_bytes,
        "qtd_linhas": qtd_linhas,
        "previa": previa,
    }
    return destino, metadados


def gravar_arquivo_aprovado(
    caminho_relativo: str,
    conteudo: str,
    base_dir: Path | str | None = None,
) -> dict[str, str]:
    """Revalida a trava física de diretório e grava o arquivo aprovado em UTF-8."""
    destino = resolver_caminho_seguro(caminho_relativo, base_dir=base_dir)
    rel_exibicao = _caminho_exibicao(destino)
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(conteudo, encoding="utf-8")
    return {
        "status": "gravado",
        "caminho": rel_exibicao,
        "mensagem": f"Arquivo gravado com sucesso em {rel_exibicao}.",
    }


def _ler_confirmacao() -> str:
    while True:
        try:
            escolha = input("[A] Aprovar | [E] Editar | [C] Cancelar > ").strip().lower()
        except (KeyboardInterrupt, EOFError):
            print()
            return "c"

        if escolha in {"a", "aprovar"}:
            return "a"
        if escolha in {"e", "editar"}:
            return "e"
        if escolha in {"c", "cancelar"}:
            return "c"

        print("Opção inválida. Digite A para aprovar, E para editar ou C para cancelar.")


def propor_e_gravar_arquivo(
    caminho_relativo: str,
    conteudo: str,
    resumo: str,
) -> dict[str, str]:
    """Propõe e grava um arquivo em UTF-8 exclusivamente dentro do diretório permitido configurado,
    sempre exigindo aprovação humana no terminal antes de gravar.

    Args:
        caminho_relativo: Caminho do arquivo relativo ao diretório permitido (ex.: 'index.html' ou 'css/estilo.css').
        conteudo: Conteúdo completo em texto UTF-8 a ser gravado no arquivo.
        resumo: Resumo curto da criação ou alteração proposta.
    """
    try:
        _, metadados = preparar_proposta_arquivo(caminho_relativo, conteudo, resumo)
    except ValueError as erro:
        mensagem = str(erro)
        print(f"\n[BLOQUEADO] {mensagem}")
        return {"status": "bloqueado", "mensagem": mensagem}

    rel_exibicao = str(metadados["caminho"])
    acao = str(metadados["acao"])
    resumo_exibicao = str(metadados["resumo"])
    tamanho_bytes = int(metadados["tamanho_bytes"])
    qtd_linhas = int(metadados["qtd_linhas"])
    previa = str(metadados["previa"])

    print("\n" + "=" * 60)
    print("PROPOSTA DE ESCRITA (Human-in-the-loop)")
    print(f"Arquivo : {rel_exibicao}")
    print(f"Ação    : {acao}")
    print(f"Resumo  : {resumo_exibicao}")
    print(f"Tamanho : {len(conteudo)} caracteres | {tamanho_bytes} bytes (UTF-8) | {qtd_linhas} linha(s)")
    print("-" * 60)
    print("Prévia do conteúdo:")
    print(previa)
    print("=" * 60)

    decisao = _ler_confirmacao()

    if decisao == "a":
        resultado = gravar_arquivo_aprovado(caminho_relativo, conteudo)
        print(f"[APROVADO] Arquivo gravado em: {resultado['caminho']}")
        return resultado

    if decisao == "e":
        try:
            ajuste = input("Descreva o ajuste desejado (ou Enter para cancelar) > ").strip()
        except (KeyboardInterrupt, EOFError):
            print()
            ajuste = ""

        if not ajuste:
            print("[CANCELADO] Nenhum arquivo foi gravado.")
            return {
                "status": "cancelado",
                "caminho": rel_exibicao,
                "mensagem": "Gravação cancelada pelo operador. Nenhum arquivo foi alterado.",
            }

        print("[EDITAR] Gravação não realizada. Ajuste enviado ao Griot.")
        return {
            "status": "editar",
            "caminho": rel_exibicao,
            "ajuste": ajuste,
            "mensagem": (
                f"O operador pediu o seguinte ajuste antes de gravar {rel_exibicao}: {ajuste}. "
                "Revise o conteúdo e proponha novamente com propor_e_gravar_arquivo."
            ),
        }

    print("[CANCELADO] Gravação cancelada. Nenhum arquivo foi alterado.")
    return {
        "status": "cancelado",
        "caminho": rel_exibicao,
        "mensagem": "Gravação cancelada pelo operador. Nenhum arquivo foi alterado.",
    }
