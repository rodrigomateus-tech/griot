from pathlib import Path


def raiz_projeto() -> Path:
    # src/griot/contexto.py -> sobe 3 níveis até a pasta griot/
    return Path(__file__).resolve().parents[2]


def carregar_contexto() -> tuple[str, str]:
    raiz = raiz_projeto()
    agent_path = raiz / "AGENT.md"
    ideia_path = raiz / "IDEIA.md"

    if not agent_path.exists():
        raise FileNotFoundError(f"Não encontrei AGENT.md em: {agent_path}")
    if not ideia_path.exists():
        raise FileNotFoundError(f"Não encontrei IDEIA.md em: {ideia_path}")

    agent_txt = agent_path.read_text(encoding="utf-8")
    ideia_txt = ideia_path.read_text(encoding="utf-8")
    return agent_txt, ideia_txt


if __name__ == "__main__":
    agent, ideia = carregar_contexto()
    print(f"OK | Raiz: {raiz_projeto()}")
    print(f"AGENT.md: {len(agent)} caracteres")
    print(f"IDEIA.md: {len(ideia)} caracteres")