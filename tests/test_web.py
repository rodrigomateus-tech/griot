import base64
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from src.griot import ferramentas, web


@pytest.fixture
def ambiente_web(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Cria uma raiz de projeto temporaria isolada para testar todas as rotas da API
    sem tocar AGENT.md, IDEIA.md ou docs/prototipo/ reais do repositorio.
    """
    raiz_tmp = tmp_path.resolve()
    (raiz_tmp / "AGENT.md").write_text("# Regras de teste\n", encoding="utf-8")
    (raiz_tmp / "IDEIA.md").write_text("# Ideia inicial\n- Item 1\n", encoding="utf-8")
    pasta_segura = raiz_tmp / "docs" / "prototipo"
    pasta_segura.mkdir(parents=True, exist_ok=True)
    (pasta_segura / "existente.md").write_text("# Antigo\nlinha 1\n", encoding="utf-8")

    monkeypatch.delenv("GRIOT_DIR", raising=False)
    monkeypatch.setattr(web, "raiz_projeto", lambda: raiz_tmp)
    monkeypatch.setattr(ferramentas, "raiz_projeto", lambda: raiz_tmp)

    app = web.criar_app(diretorio_alvo="docs/prototipo/")
    with TestClient(app) as client:
        yield client, app, raiz_tmp, pasta_segura

    ferramentas.configurar_diretorio_permitido(None)


def test_rotas_estaticas_e_status(ambiente_web) -> None:
    client, _, _, _ = ambiente_web

    r_home = client.get("/")
    assert r_home.status_code == 200
    assert "text/html" in r_home.headers["content-type"]

    r_status = client.get("/api/status")
    assert r_status.status_code == 200
    dados = r_status.json()
    assert dados["pasta_segura"]["exibicao"] == "docs/prototipo/"
    assert dados["agent_md"]["presente"] is True
    assert dados["ideia_md"]["presente"] is True
    assert dados["limites"]["max_image_bytes"] == web.MAX_IMAGE_BYTES
    assert "LLM_API_KEY" not in r_status.text


def test_pasta_segura_lista_le_e_bloqueia_traversal(ambiente_web) -> None:
    client, _, _, _ = ambiente_web

    r_lista = client.get("/api/pasta")
    assert r_lista.status_code == 200
    nomes = [a["nome"] for a in r_lista.json()["arquivos"]]
    assert "existente.md" in nomes

    r_arq = client.get("/api/pasta/arquivo", params={"caminho": "existente.md"})
    assert r_arq.status_code == 200
    assert "# Antigo" in r_arq.json()["conteudo"]

    for ataque in ["../IDEIA.md", "../../AGENT.md", "src/griot/web.py", ".env", "/etc/passwd"]:
        r_blk = client.get("/api/pasta/arquivo", params={"caminho": ataque})
        assert r_blk.status_code == 403


def test_ideia_leitura_gravacao_e_conflito_409(ambiente_web) -> None:
    client, _, raiz_tmp, _ = ambiente_web

    r1 = client.get("/api/ideia")
    assert r1.status_code == 200
    meta = r1.json()
    assert meta["existe"] is True
    assert "# Ideia inicial" in meta["conteudo"]

    # Salvar com hash e mtime corretos funciona
    r_ok = client.put(
        "/api/ideia",
        json={
            "conteudo": "# Ideia atualizada\n- Item 2\n",
            "base_hash": meta["hash"],
            "base_mtime_ns": meta["mtime_ns"],
            "forcar": False,
        },
    )
    assert r_ok.status_code == 200
    novo = r_ok.json()
    assert novo["salvo"] is True
    assert (raiz_tmp / "IDEIA.md").read_text(encoding="utf-8") == "# Ideia atualizada\n- Item 2\n"

    # Salvar com hash antigo detecta conflito e retorna 409 sem sobrescrever
    r_conf = client.put(
        "/api/ideia",
        json={
            "conteudo": "# Sobrescrita indevida\n",
            "base_hash": meta["hash"],
            "base_mtime_ns": meta["mtime_ns"],
            "forcar": False,
        },
    )
    assert r_conf.status_code == 409
    assert r_conf.json()["conflito"] is True
    assert (raiz_tmp / "IDEIA.md").read_text(encoding="utf-8") == "# Ideia atualizada\n- Item 2\n"


def test_validacao_de_imagens_400_e_413(ambiente_web) -> None:
    client, _, _, _ = ambiente_web

    assert client.post("/api/chat", json={"message": ""}).status_code == 400

    assert (
        client.post(
            "/api/chat",
            json={
                "message": "oi",
                "image": {
                    "data_base64": base64.b64encode(b"texto").decode(),
                    "mime_type": "text/plain",
                    "filename": "a.txt",
                },
            },
        ).status_code
        == 400
    )

    assert (
        client.post(
            "/api/chat",
            json={
                "message": "oi",
                "image": {
                    "data_base64": base64.b64encode(b"NAO_EH_PNG").decode(),
                    "mime_type": "image/png",
                    "filename": "falso.png",
                },
            },
        ).status_code
        == 400
    )

    grande = b"\x89PNG\r\n\x1a\n" + (b"\x00" * (web.MAX_IMAGE_BYTES + 64))
    assert (
        client.post(
            "/api/chat",
            json={
                "message": "grande",
                "image": {
                    "data_base64": base64.b64encode(grande).decode(),
                    "mime_type": "image/png",
                    "filename": "grande.png",
                },
            },
        ).status_code
        == 413
    )

    media = b"\x89PNG\r\n\x1a\n" + (b"\x00" * (3 * 1024 * 1024))
    media_b64 = base64.b64encode(media).decode()
    assert (
        client.post(
            "/api/chat",
            json={
                "message": "duas imagens",
                "images": [
                    {"data_base64": media_b64, "mime_type": "image/png", "filename": "1.png"},
                    {"data_base64": media_b64, "mime_type": "image/png", "filename": "2.png"},
                ],
            },
        ).status_code
        == 413
    )


def test_fluxo_human_in_the_loop_aprovar_e_desfazer(ambiente_web) -> None:
    client, app, _, pasta_segura = ambiente_web
    sessao = app.state.sessao

    fc = SimpleNamespace(
        name="propor_e_gravar_arquivo",
        id="call-1",
        args={
            "caminho_relativo": "existente.md",
            "conteudo": "# Proposto pelo modelo\n",
            "resumo": "Atualiza documento",
        },
    )
    respostas = [
        SimpleNamespace(
            candidates=[
                SimpleNamespace(
                    content=SimpleNamespace(
                        parts=[SimpleNamespace(text="Preparei a proposta.", thought=False)]
                    )
                )
            ],
            function_calls=[fc],
        ),
        SimpleNamespace(
            candidates=[
                SimpleNamespace(
                    content=SimpleNamespace(
                        parts=[SimpleNamespace(text="Gravado com sucesso.", thought=False)]
                    )
                )
            ],
            function_calls=[],
        ),
    ]

    class _ChatSimulado:
        def __init__(self) -> None:
            self.idx = 0

        def send_message(self, _partes):
            r = respostas[self.idx]
            self.idx += 1
            return r

    sessao._conversas["conv-teste"] = web.ConversaSessao(chat=_ChatSimulado())

    # 1) Proposta pendente
    r_chat = client.post(
        "/api/chat", json={"conversation_id": "conv-teste", "message": "edite existente.md"}
    )
    assert r_chat.status_code == 200
    proposta = r_chat.json()["proposals"][0]
    assert proposta["conteudo_anterior"] == "# Antigo\nlinha 1\n"

    # Enquanto pendente, novo chat na mesma conversa e bloqueado com 409
    assert (
        client.post(
            "/api/chat", json={"conversation_id": "conv-teste", "message": "outra"}
        ).status_code
        == 409
    )

    # 2) Aprovar com conteudo editado pelo usuario
    r_dec = client.post(
        f"/api/proposals/{proposta['id']}/decide",
        json={"decisao": "aprovar", "conteudo_editado": "# Ajustado pelo humano\n"},
    )
    assert r_dec.status_code == 200
    assert (pasta_segura / "existente.md").read_text(encoding="utf-8") == "# Ajustado pelo humano\n"
    assert r_dec.json()["reply"] == "Gravado com sucesso."

    # 3) Desfazer restaura versao anterior via trava fisica
    r_undo = client.post(f"/api/proposals/{proposta['id']}/undo")
    assert r_undo.status_code == 200
    assert (pasta_segura / "existente.md").read_text(encoding="utf-8") == "# Antigo\nlinha 1\n"

    # 4) Remover conversa e validar 404 para proposta inexistente
    assert client.delete("/api/conversations/conv-teste").json()["removida"] is True
    assert client.post("/api/proposals/inexistente/decide", json={"decisao": "cancelar"}).status_code == 404
    assert client.post("/api/proposals/inexistente/undo").status_code == 404


def test_fluxo_human_in_the_loop_cancelar_nao_altera_disco(ambiente_web) -> None:
    client, app, _, pasta_segura = ambiente_web
    sessao = app.state.sessao

    fc = SimpleNamespace(
        name="propor_e_gravar_arquivo",
        id="call-cancel",
        args={
            "caminho_relativo": "nao-criar.md",
            "conteudo": "conteudo descartado",
            "resumo": "Teste cancelamento",
        },
    )
    respostas = [
        SimpleNamespace(
            candidates=[
                SimpleNamespace(
                    content=SimpleNamespace(
                        parts=[SimpleNamespace(text="Propondo arquivo.", thought=False)]
                    )
                )
            ],
            function_calls=[fc],
        ),
        SimpleNamespace(
            candidates=[
                SimpleNamespace(
                    content=SimpleNamespace(
                        parts=[SimpleNamespace(text="Cancelamento registrado.", thought=False)]
                    )
                )
            ],
            function_calls=[],
        ),
    ]

    class _ChatSimulado:
        def __init__(self) -> None:
            self.idx = 0

        def send_message(self, _partes):
            r = respostas[self.idx]
            self.idx += 1
            return r

    sessao._conversas["conv-cancel"] = web.ConversaSessao(chat=_ChatSimulado())

    r_chat = client.post(
        "/api/chat", json={"conversation_id": "conv-cancel", "message": "crie nao-criar.md"}
    )
    proposta = r_chat.json()["proposals"][0]

    r_dec = client.post(
        f"/api/proposals/{proposta['id']}/decide",
        json={"decisao": "cancelar"},
    )
    assert r_dec.status_code == 200
    assert not (pasta_segura / "nao-criar.md").exists()
    assert r_dec.json()["proposal"]["status"] == "cancelado"
