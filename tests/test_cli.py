from contextlib import redirect_stdout
import io
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.griot import cli, ferramentas


class _Erro503(Exception):
    code = 503


def test_parser_aceita_flags_cli_e_web() -> None:
    args = cli.criar_parser().parse_args(
        ["--web", "--dir", "sandbox/teste", "--host", "127.0.0.1", "--port", "9000"]
    )
    assert args.web is True
    assert args.diretorio_alvo == "sandbox/teste"
    assert args.host == "127.0.0.1"
    assert args.port == 9000


def test_resolver_dir_configurado_respeita_precedencia(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GRIOT_DIR", "sandbox/do-env")
    assert cli.resolver_dir_configurado("sandbox/do-cli") == "sandbox/do-cli"
    assert cli.resolver_dir_configurado(None) == "sandbox/do-env"
    monkeypatch.delenv("GRIOT_DIR", raising=False)
    assert cli.resolver_dir_configurado(None) == ferramentas.DIR_PADRAO


def test_eh_erro_503_identifica_codigo_e_mensagem() -> None:
    assert cli._eh_erro_503(_Erro503("indisponivel")) is True
    assert cli._eh_erro_503(RuntimeError("503 UNAVAILABLE overloaded")) is True
    assert cli._eh_erro_503(RuntimeError("400 INVALID_ARGUMENT")) is False


def test_enviar_com_retry_recupera_de_503(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "ESPERAS_RETRY_503", (0, 0, 0))
    tentativas = {"n": 0}
    registradas: list[tuple[int, int, int]] = []

    class _ChatInstavel:
        def send_message(self, msg: str):
            tentativas["n"] += 1
            if tentativas["n"] < 3:
                raise _Erro503("503 UNAVAILABLE")
            return SimpleNamespace(text="resposta recuperada")

    resp = cli.enviar_com_retry(
        _ChatInstavel(),
        "ola",
        on_retry=lambda t, tot, esp: registradas.append((t, tot, esp)),
    )
    assert resp.text == "resposta recuperada"
    assert len(registradas) == 2


def test_enviar_com_retry_propaga_erro_nao_503(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "ESPERAS_RETRY_503", (0, 0, 0))

    class _ChatErro400:
        def send_message(self, msg: str):
            raise ValueError("400 BAD REQUEST")

    with pytest.raises(ValueError, match="400 BAD REQUEST"):
        cli.enviar_com_retry(_ChatErro400(), "ola")


def test_terminal_ui_respeita_no_color_e_term_dumb(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setenv("TERM", "dumb")
    monkeypatch.setenv("LLM_API_KEY", "chave-ficticia-teste")
    pasta = tmp_path / "segura"
    pasta.mkdir()
    (pasta / "exemplo.md").write_text("# Ola\n", encoding="utf-8")

    ferramentas.configurar_diretorio_permitido(str(pasta))
    try:
        ui = cli._TerminalUI()
        buf = io.StringIO()
        with redirect_stdout(buf):
            ui.banner_inicial()
            ui.cabecalho("gemini-3.5-flash-lite", "docs/prototipo/")
            ui.mostrar_ajuda()
            ui.mostrar_pasta()
            ui.mostrar_modelo("gemini-3.5-flash-lite")

        saida = buf.getvalue()
        assert "\x1b[" not in saida
        assert "Criado por Rodrigo Mateus" in saida
        assert "/ajuda" in saida
        assert "/pasta" in saida
        assert "/ideia" in saida
        assert "/modelo" in saida
        assert "/limpar" in saida
        assert "exemplo.md" in saida
        assert "chave-ficticia-teste" not in saida
    finally:
        ferramentas.configurar_diretorio_permitido(None)
