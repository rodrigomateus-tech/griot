# Griot v2

Usar modelos de linguagem para programar costuma trazer um dilema direto: quanto mais autonomia você entrega ao agente, maior o risco de ele sobrescrever arquivos sensíveis, fugir do escopo combinado ou aplicar mudanças silenciosas no repositório.

O **Griot v2** nasceu do zero, em **Python e FastAPI**, justamente para resolver esse problema. Ele é um projeto de engenharia de software supervisionada focado em **execução assistida por LLM com aprovação humana explícita (*human-in-the-loop*) e isolamento físico de escrita**.

Na tradição da África Ocidental, o *griot* (ou *griô*) é o guardião da memória coletiva, responsável por preservar a história e manter a continuidade entre gerações. Levado para o desenvolvimento de software, o agente lê o contexto do projeto, mantém a coerência entre cada decisão e propõe código de forma transparente — mas nunca grava nada sem a sua permissão.

---

## O que mudou da v1 para a v2

A **v1** nasceu como um agente CLI enxuto no terminal com leitura de contexto e confirmação humana antes de gravar. Na **v2**, o Griot manteve o CLI intacto e ganhou uma arquitetura mais completa:

- **Interface web local em FastAPI (`127.0.0.1:8000`):** experiência de chat em HTML, CSS e JavaScript puros, cartões de aprovação com diff linha a linha, desfazer backup, temas claro e escuro, painel de acessibilidade e anexos de imagem validados até 5 MB.
- **Separação entre identidade do agente e contexto do projeto:** as regras centrais do Griot passaram a ficar em código (`src/griot/identidade.py`), deixando `AGENT.md` e `IDEIA.md` dedicados apenas ao projeto do usuário.
- **Editor de `IDEIA.md` com detecção de conflito:** verificação de hash SHA-256 e `mtime` no disco, respondendo com HTTP `409` caso o arquivo tenha mudado externamente.
- **Terminal v2 e comandos curtos:** wordmark geométrico na paleta Cerâmica e Mata, comandos de barra (`/ajuda`, `/pasta`, `/ideia`, `/modelo`, `/limpar`), retry 503 interativo e entrada simplificada via `griot`, `griot --web`, `griot-web` e `.\griot.ps1`.
- **Testes automatizados com `pytest`:** suíte dedicada em `tests/` cobrindo trava física, precedência de identidade, CLI e rotas da API FastAPI.

---

## Como o Griot funciona na prática

Em vez de confiar apenas em instruções de texto para conter o modelo, o Griot combina regras de contexto com travas determinísticas escritas em código Python:

- **Duas interfaces sobre o mesmo núcleo:** você escolhe entre trabalhar no terminal (CLI minimalista com suporte opcional a `rich` e fallback limpo em ANSI ou ASCII puro) ou na interface web local em FastAPI (`127.0.0.1:8000`), construída em HTML, CSS e JavaScript puros, sem etapa de build, com temas claro e escuro, painel de acessibilidade e anexos de imagem de até 5 MB.
- **Aprovação humana obrigatória:** sempre que o modelo propõe criar ou alterar um arquivo, a execução pausa e mostra o caminho, o resumo e a prévia (com diff linha a linha na interface web). Você decide se quer **Aprovar** (`A`), **Editar** antes de gravar (`E`) ou **Cancelar** (`C`).
- **Trava física de escrita em `src/griot/ferramentas.py`:** toda proposta passa por `resolver_caminho_seguro` antes mesmo de ir para a prévia e é revalidada em `gravar_arquivo_aprovado` no instante da gravação. Por padrão, apenas `docs/prototipo/` aceita escrita (configurável por `--dir` ou pela variável `GRIOT_DIR`). Qualquer tentativa de usar `..`, caminhos absolutos, prefixos de unidade ou tocar áreas protegidas (`src`, `.env`, `.git`, `.venv`, `AGENT.md`, `IDEIA.md`, `requirements.txt` e a própria raiz) é recusada automaticamente.
- **Identidade base separada em `src/griot/identidade.py` e `src/griot/contexto.py`:** as diretrizes fixas do Griot entram sempre no início do *system instruction*, acima de `AGENT.md` (padrões do projeto) e `IDEIA.md` (requisitos do ciclo atual). Essa separação atua como defesa em profundidade contra sobrescritas de contexto, enquanto a trava física em `src/griot/ferramentas.py` garante o bloqueio determinístico no disco.
- **Edição segura de `IDEIA.md` com detecção de conflito:** na interface web, a gaveta de edição de `IDEIA.md` acompanha o hash SHA-256 e a data de modificação (`mtime`) do arquivo no disco. Se você editar o arquivo por fora (no VS Code ou terminal), o servidor responde com HTTP `409`, evita sobrescrita acidental e oferece comparação direta antes de salvar.
- **Resiliência contra `503 UNAVAILABLE`:** quando a API do Gemini fica temporariamente sobrecarregada, o Griot faz retentativas automáticas com intervalos crescentes (`1s`, `2s` e `4s`) e preserva sua mensagem, permitindo **Tentar agora** ou **Parar** tanto no terminal quanto na interface web.

---

## Demonstração visual

### Interface web local

![Interface web local do Griot](docs/assets/web-ui.png)

### Sessão no terminal

![Sessão do Griot no terminal](docs/assets/cli-session.png)

---

## Instalação e configuração

### 1. Crie o ambiente virtual e instale as dependências

No Windows (PowerShell):

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# Habilita os comandos curtos `griot` e `griot-web` no ambiente virtual
pip install -e .

# Opcional: instala `rich` para renderização aprimorada no terminal
pip install -e ".[ui]"
```

No Linux e macOS:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pip install -e .
```

### 2. Configure o `.env` e o `IDEIA.md`

O repositório traz modelos prontos para configuração local sem expor credenciais nem anotações pessoais:

```powershell
Copy-Item .env.example .env
Copy-Item IDEIA.example.md IDEIA.md
```

No `.env`, informe sua chave do Gemini em `LLM_API_KEY`:

```env
LLM_PROVIDER=gemini
LLM_API_KEY=sua_chave_aqui
LLM_MODEL=gemini-3.5-flash-lite
```

Depois, descreva no seu `IDEIA.md` o escopo do projeto que você quer construir neste ciclo. Se quiser apontar outra pasta segura como padrão sem passar `--dir` toda vez, defina `GRIOT_DIR=caminho/da/pasta` no `.env` ou nas variáveis de ambiente do sistema.

> **Privacidade no Git:** `.env`, `IDEIA.md`, `docs/prototipo/`, registros pessoais em `docs/ideias/` (exceto `docs/ideias/exemplo-ideia.md`) e a logo local em `src/griot/static/assets/griot-logo.png` já estão no `.gitignore`.

---

## Como executar

### Comandos curtos (após `pip install -e .`)

```bash
# Abrir o Griot no terminal usando a pasta segura padrão (docs/prototipo/)
griot

# Subir a interface web local em http://127.0.0.1:8000
griot --web
# ou diretamente
griot-web

# Definir outra pasta segura para a sessão
griot --dir sandbox/teste-griot
griot --web --dir sandbox/teste-griot
```

### Atalho no Windows (PowerShell)

Na raiz do repositório, você também pode usar o script `griot.ps1`, que detecta automaticamente o `.venv` e repassa todos os argumentos para o CLI sem duplicar lógica:

```powershell
.\griot.ps1
.\griot.ps1 --web
.\griot.ps1 --dir sandbox/teste-griot
```

### Execução direta via módulo Python

```bash
# Ver ajuda e opções disponíveis
python -m src.griot.cli --help

# Abrir o CLI no terminal
python -m src.griot.cli

# Subir a interface web local
python -m src.griot.web
# ou
python -m src.griot.cli --web
```

---

## Comandos da sessão no terminal

Durante uma conversa ativa no CLI, você pode usar comandos de barra para inspecionar o ambiente sem interromper o histórico:

| Comando | O que faz |
| :--- | :--- |
| `/ajuda` ou `/?` | Lista todos os comandos disponíveis na sessão |
| `/status` | Mostra o modelo ativo, a pasta segura e o modo de operação |
| `/pasta` | Lista arquivos em modo somente leitura dentro da pasta segura ativa |
| `/ideia` | Exibe resumo, tamanho e hash curto SHA-256 de `IDEIA.md` |
| `/modelo` | Mostra o modelo ativo, o status da chave de API e a política de retry 503 |
| `/limpar` | Limpa a tela do terminal mantendo o contexto da conversa |
| `sair`, `exit` ou `quit` | Encerra a sessão com segurança |

---

## Estrutura do projeto

- `pyproject.toml`: empacotamento em layout `src`, dependências e entry points `griot` e `griot-web`.
- `griot.ps1`: atalho PowerShell que delega diretamente para `python -m src.griot.cli`.
- `requirements.txt`: dependências principais (`google-genai`, `python-dotenv`, `fastapi`, `uvicorn` e `pytest`).
- `AGENT.md`: padrões de engenharia e regras do projeto do usuário (contexto secundário).
- `IDEIA.example.md` e `.env.example`: modelos versionados para configuração local.
- `docs/ideias/`: caderno local para arquivar ciclos anteriores de ideias (mantém versionado apenas [exemplo-ideia.md](docs/ideias/exemplo-ideia.md)).
- `docs/prototipo/`: pasta segura padrão onde o agente propõe e grava arquivos mediante aprovação.
- `src/griot/identidade.py`: identidade base do agente (`IDENTIDADE_GRIOT`) e metadados de autoria (`AUTORIA_GRIOT`).
- `src/griot/contexto.py`: leitura de `AGENT.md` e `IDEIA.md` e montagem do *system instruction* com precedência de `IDENTIDADE_GRIOT`.
- `src/griot/ferramentas.py`: trava física de diretório, preparação de propostas e gravação supervisionada.
- `src/griot/cli.py`: interface de terminal com wordmark geométrico, paleta Cerâmica e Mata, comandos de barra, retry 503 interativo e modo `--web`.
- `src/griot/web.py`: servidor FastAPI local (`127.0.0.1:8000`) com APIs de chat, propostas, desfazer backup, pasta segura, edição com detecção de conflito em `IDEIA.md` e validação de imagens até 5 MB.
- `src/griot/static/index.html`: interface web acessível em HTML, CSS e JS puros, com temas claro e escuro, painel de acessibilidade e cartões de aprovação com diff.
- `src/griot/__main__.py`: ponto de entrada para execução como módulo `griot`.
- `tests/`: suíte automatizada em `pytest` cobrindo trava física, precedência de identidade, CLI e endpoints da interface web.

---

## Testes automatizados

A suíte em `tests/` valida as travas de segurança e o comportamento do CLI e da API FastAPI sem depender de chamadas externas à API do Gemini nem alterar seu `IDEIA.md` local:

```powershell
pytest -v
```

Os testes cobrem bloqueio de *path traversal* e áreas protegidas em `src/griot/ferramentas.py`, precedência de `IDENTIDADE_GRIOT` contra *prompt injection*, comandos e modo `NO_COLOR` do CLI, validação de imagens (`400` e `413`), conflito `409` em `IDEIA.md` e o ciclo completo de aprovação e desfazer na API web.

---

## Autoria

**Rodrigo Mateus Marques da Silva** (também conhecido como *Mateus* e *Rexona*)

Estudante de Sistemas de Informação (UVA) e desenvolvedor em formação com foco em automação, IA aplicada e engenharia de software - estagiário de Desenvolvimento com IA no Mercado Eletrônico (via DiverseDEV e Ada Tech) e fundador da RM Tech Solutions.

- **LinkedIn:** [linkedin.com/in/rodrigo-mateus-ti](https://www.linkedin.com/in/rodrigo-mateus-ti)
- **GitHub:** [github.com/rodrigomateus-tech](https://github.com/rodrigomateus-tech)
