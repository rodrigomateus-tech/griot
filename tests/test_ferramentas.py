from pathlib import Path
import pytest

from src.griot import ferramentas


@pytest.fixture
def pasta_segura_tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    destino = tmp_path / "prototipo"
    destino.mkdir(parents=True, exist_ok=True)
    monkeypatch.delenv("GRIOT_DIR", raising=False)
    ferramentas.configurar_diretorio_permitido(str(destino))
    try:
        yield destino.resolve()
    finally:
        ferramentas.configurar_diretorio_permitido(None)


@pytest.mark.parametrize(
    "base_bloqueada",
    [
        ".",
        "src",
        "src/griot",
        ".env",
        ".env.example",
        ".git",
        ".venv",
        "AGENT.md",
        "IDEIA.md",
        "requirements.txt",
        "README.md",
    ],
)
def test_configurar_diretorio_bloqueia_areas_protegidas(base_bloqueada: str) -> None:
    try:
        with pytest.raises(ValueError):
            ferramentas.configurar_diretorio_permitido(base_bloqueada)
    finally:
        ferramentas.configurar_diretorio_permitido(None)


@pytest.mark.parametrize(
    "caminho_proibido",
    [
        "",
        "   ",
        ".",
        "..",
        "../IDEIA.md",
        "sub/../../IDEIA.md",
        "src/griot/web.py",
        ".env",
        ".env.example",
        "AGENT.md",
        "IDEIA.md",
        "requirements.txt",
        "/etc/passwd",
        "\\Windows\\win.ini",
        "C:/Windows/win.ini",
        "C:relativo.txt",
        "arquivo:stream.txt",
        "nulo\x00.txt",
    ],
)
def test_resolver_caminho_seguro_bloqueia_escapes(
    pasta_segura_tmp: Path, caminho_proibido: str
) -> None:
    with pytest.raises(ValueError):
        ferramentas.resolver_caminho_seguro(caminho_proibido)


def test_resolver_caminho_seguro_aceita_relativo_e_subpasta(pasta_segura_tmp: Path) -> None:
    destino = ferramentas.resolver_caminho_seguro("css/estilo.css")
    assert destino == (pasta_segura_tmp / "css" / "estilo.css").resolve()
    assert destino.is_relative_to(pasta_segura_tmp)


def test_resolver_caminho_seguro_remove_prefixo_repetido_da_pasta(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("GRIOT_DIR", raising=False)
    ferramentas.configurar_diretorio_permitido("docs/prototipo/")
    try:
        d1 = ferramentas.resolver_caminho_seguro("pagina.html")
        d2 = ferramentas.resolver_caminho_seguro("docs/prototipo/pagina.html")
        assert d1 == d2
    finally:
        ferramentas.configurar_diretorio_permitido(None)


def test_preparar_proposta_nao_grava_e_gravar_aprovado_persiste_utf8(
    pasta_segura_tmp: Path,
) -> None:
    destino, meta = ferramentas.preparar_proposta_arquivo(
        caminho_relativo="notas/guia.md",
        conteudo="Linha 1: ação\nLinha 2: aprovação\n",
        resumo="Cria guia inicial",
    )
    assert not destino.exists()
    assert meta["existe"] is False
    assert meta["qtd_linhas"] == 2
    assert meta["resumo"] == "Cria guia inicial"

    resultado = ferramentas.gravar_arquivo_aprovado(
        caminho_relativo="notas/guia.md",
        conteudo="Linha 1: ação\nLinha 2: aprovação\n",
    )
    assert resultado["status"] == "gravado"
    assert destino.is_file()
    assert destino.read_text(encoding="utf-8") == "Linha 1: ação\nLinha 2: aprovação\n"


def test_resolver_caminho_bloqueia_diretorio_existente(pasta_segura_tmp: Path) -> None:
    (pasta_segura_tmp / "subpasta").mkdir()
    with pytest.raises(ValueError):
        ferramentas.resolver_caminho_seguro("subpasta")


def test_formatar_previa_trunca_textos_longos() -> None:
    conteudo = "\n".join(f"linha {i}" for i in range(30))
    previa = ferramentas.formatar_previa(conteudo, max_linhas=5)
    assert "linha 0" in previa
    assert "linha 4" in previa
    assert "linha 5" not in previa
    assert "prévia truncada" in previa
