# Griot

**Griot** (também grafado *griô*, ou *griotte* no feminino) é uma figura tradicional da África Ocidental: historiador, contador de histórias, poeta, conselheiro e músico responsável por preservar e transmitir a memória coletiva por meio da oralidade.

Este projeto leva essa ideia para a engenharia de software. O **Griot** é um agente de linha de comando que lê o contexto do seu projeto (`AGENT.md` e `IDEIA.md`), mantém a continuidade entre cada etapa e constrói o código junto com você, sempre sob supervisão humana.

## O que é e como funciona

O Griot é um agente CLI de engenharia supervisionado (*human-in-the-loop*), escrito em Python e integrado à API do Gemini (`google-genai`).

1. **Leitura de contexto:** ao iniciar, o agente carrega `AGENT.md` (regras fixas de trabalho e segurança) e `IDEIA.md` (objetivo e escopo do ciclo atual) como instrução de sistema.
2. **Proposta com prévia:** antes de criar ou atualizar qualquer arquivo, o Griot mostra no terminal o caminho relativo, se vai criar ou sobrescrever, um resumo da mudança, o tamanho e uma prévia do conteúdo.
3. **Aprovação humana obrigatória:** nada é gravado sem a sua confirmação direta no terminal:
   - `[A] Aprovar`: grava o arquivo em UTF-8 na pasta permitida.
   - `[E] Editar`: pausa sem gravar, pergunta qual ajuste você quer fazer e devolve a instrução ao agente para revisar a proposta.
   - `[C] Cancelar`: cancela a operação sem alterar nenhum arquivo.
4. **Retry automático:** quando a API retorna o erro temporário `503 UNAVAILABLE`, o CLI tenta novamente até 3 vezes (com pausas de 1s, 2s e 4s) sem derrubar a sessão.

## Segurança e trava física

A escrita de arquivos é controlada por uma trava em código (`src/griot/ferramentas.py`), sem depender da boa vontade do modelo:

- **Pasta permitida:** o Griot usa primeiro o caminho passado em `--dir`; se não for informado, usa a variável de ambiente `GRIOT_DIR`; se nenhuma das duas estiver definida, usa `docs/prototipo/` como padrão.
- **Caminhos bloqueados:** qualquer tentativa de escapar da pasta permitida com `..`, usar caminhos absolutos, prefixos de unidade (`:`) ou gravar em áreas protegidas do repositório (`.env`, `.env.example`, `src`, `.git`, `.venv`, `AGENT.md`, `IDEIA.md`, `requirements.txt` e a própria raiz do projeto) é recusada automaticamente.
- A ferramenta exposta ao modelo aceita apenas `caminho_relativo`, `conteudo` e `resumo`, sem permitir que o modelo altere a pasta autorizada.

## Chave de API e uso em outros projetos

Para rodar o Griot de verdade, cada pessoa precisa configurar dois arquivos locais a partir dos modelos do repositório:

1. **Chave da API (`.env`):** copie `.env.example` para `.env` e adicione sua própria chave do Gemini.
2. **Ideia do ciclo (`IDEIA.md`):** copie `IDEIA.example.md` para `IDEIA.md` e descreva o objetivo e o escopo do projeto que você quer construir.

Tanto `.env` quanto `IDEIA.md` (além dos arquivos em `docs/prototipo/` e dos seus registros pessoais em `docs/ideias/`) já estão no `.gitignore` para não irem para o Git.

Para usar o Griot em outro projeto ou nova ideia, basta atualizar o seu `IDEIA.md` local, arquivar o ciclo anterior em `docs/ideias/` se quiser manter o histórico e apontar a pasta de destino com `--dir` ou `GRIOT_DIR`.

## Como funciona a pasta `docs/ideias/`

A pasta `docs/ideias/` serve como caderno local para guardar o histórico e os registros de cada ciclo de ideia trabalhado com o Griot (como `docs/ideias/AAAA-MM-nome-do-projeto.md`).

Por segurança e privacidade, o `.gitignore` ignora tudo dentro de `docs/ideias/` e mantém versionado apenas [docs/ideias/exemplo-ideia.md](docs/ideias/exemplo-ideia.md) como modelo de referência.

## Instalação e comandos

### 1. Criar ambiente virtual e instalar dependências

No Windows (PowerShell):

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

No Linux e macOS:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. Configurar `.env` e `IDEIA.md`

Copie `.env.example` para `.env` e `IDEIA.example.md` para `IDEIA.md`:

```powershell
Copy-Item .env.example .env
Copy-Item IDEIA.example.md IDEIA.md
```

No `.env`, preencha `LLM_API_KEY` com a sua chave do Gemini:

```env
LLM_PROVIDER=gemini
LLM_API_KEY=sua_chave_aqui
LLM_MODEL=gemini-3.5-flash-lite
```

Depois, edite o seu `IDEIA.md` local com o escopo do projeto que o Griot vai ajudar a construir.

Se quiser fixar outra pasta padrão sem passar `--dir` toda vez, adicione `GRIOT_DIR=caminho/da/pasta` no `.env` ou nas variáveis de ambiente do sistema.

### 3. Comandos principais

```bash
# Mostrar ajuda e opções disponíveis
python -m src.griot.cli --help

# Iniciar o Griot usando a pasta padrão (docs/prototipo/)
python -m src.griot.cli

# Iniciar o Griot apontando para outra pasta permitida
python -m src.griot.cli --dir sandbox/teste-griot
```

Com `src` no `PYTHONPATH`, também é possível executar o pacote diretamente como módulo:

```powershell
$env:PYTHONPATH="src"
python -m griot --help
```

## Estrutura de arquivos

- `AGENT.md`: regras fixas de conduta, fluxo de trabalho e segurança do Griot.
- `IDEIA.example.md`: modelo de PRD do ciclo para copiar localmente como `IDEIA.md`.
- `.env.example`: modelo de configuração sem credenciais reais para copiar como `.env`.
- `requirements.txt`: dependências Python (`google-genai`, `python-dotenv` e `pytest`).
- `docs/ideias/exemplo-ideia.md`: modelo versionado para registrar o histórico local de ideias em `docs/ideias/`.
- `docs/prototipo/`: pasta padrão local (ignorada pelo Git) onde o protótipo alvo é gerado.
- `src/griot/cli.py`: loop de conversa no terminal, suporte a `--help` e `--dir` e retry para erro 503.
- `src/griot/contexto.py`: identifica a raiz do repositório e lê `AGENT.md` e `IDEIA.md`.
- `src/griot/ferramentas.py`: trava física de diretório e confirmação humana antes de gravar.
- `src/griot/__main__.py`: ponto de entrada para rodar com `python -m griot`.

## Próximos passos (v2+)

- **Interface web local:** criar um painel simples no navegador para revisar diffs e aprovar, editar ou cancelar mudanças visualmente.
- **Modo de simulação (`--dry-run`):** avaliar um modo simulado para testar o fluxo de proposta, trava de diretório e aprovação sem precisar de chave de API.

## Autoria / Criador

**Rodrigo Mateus Marques da Silva** (também conhecido como *Mateus* / *Rexona*)

Estudante de Sistemas de Informação (UVA), desenvolvedor em formação com foco em automação, IA aplicada e engenharia de software — estagiário de Desenvolvimento com IA no Mercado Eletrônico (via DiverseDEV/Ada Tech) e fundador da RM Tech Solutions.

- **LinkedIn:** [linkedin.com/in/rodrigo-mateus-ti](https://www.linkedin.com/in/rodrigo-mateus-ti)
- **GitHub:** [github.com/rodrigomateus-tech](https://github.com/rodrigomateus-tech)
