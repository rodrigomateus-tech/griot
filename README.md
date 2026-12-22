# Griot

**Griot** (também grafado *griô*, ou *griotte* no feminino) é uma figura tradicional da África Ocidental — historiador, contador de histórias, poeta, conselheiro e músico responsável por preservar e transmitir a memória coletiva por meio da oralidade.

Este projeto traz esse significado para a engenharia de software: o **Griot** é um agente CLI que ouve o contexto do seu projeto (`AGENT.md` e `IDEIA.md`), preserva a continuidade de cada ciclo e constrói o código passo a passo junto com você — sempre sob supervisão humana.

---

## O que é e como funciona

O Griot é um agente CLI de engenharia supervisionado (*human-in-the-loop*) em Python, integrado à API do Gemini (`google-genai`).

1. **Leitura de contexto:** ao iniciar, carrega `AGENT.md` (regras fixas de conduta e segurança) e `IDEIA.md` (PRD e escopo do ciclo atual) como instrução de sistema.
2. **Proposta com prévia:** quando propõe criar ou atualizar um arquivo, o Griot exibe no terminal o caminho relativo, a ação (criar/sobrescrever), o resumo da mudança, o tamanho e a prévia do conteúdo.
3. **Aprovação humana explícita:** nenhum arquivo é gravado sem confirmação direta no terminal:
   - `[A] Aprovar` — grava o arquivo em UTF-8 no diretório permitido.
   - `[E] Editar` — pausa sem gravar, coleta um ajuste curto no terminal e devolve ao agente para revisar a proposta.
   - `[C] Cancelar` — cancela sem alterar nenhum arquivo.
4. **Resiliência a instabilidades:** chamadas à API contam com retry automático para erros transitórios `503 UNAVAILABLE` (até 3 retentativas com esperas de `1s`, `2s` e `4s`).

---

## Segurança e trava física

A gravação de arquivos é controlada por uma trava física em código (`src/griot/ferramentas.py`), independente do modelo de IA:

- **Diretório permitido (precedência):** `--dir` → variável de ambiente `GRIOT_DIR` → padrão `docs/prototipo/`.
- **Bloqueios ativos:**
  - *Path traversal* (`..`) ou qualquer caminho resolvido fora do diretório permitido.
  - Caminhos absolutos e prefixos de unidade/stream (`:`).
  - Áreas e arquivos protegidos do repositório (`.env`, `.env.example`, `src`, `.git`, `.venv`, `AGENT.md`, `IDEIA.md`, `requirements.txt` e a própria raiz do repositório).
- O modelo só recebe a ferramenta de proposta com assinatura fixa (`caminho_relativo`, `conteudo`, `resumo`), sem poder redefinir o diretório base permitido.

---

## Chave de API e uso em outros projetos

- **Chave própria obrigatória:** para uso real com o Gemini, cada pessoa precisa configurar sua própria chave de API em um arquivo `.env` local (criado a partir de `.env.example`). O arquivo `.env` fica fora do Git via `.gitignore` e nunca deve ser versionado.
- **Reuso em outro projeto ou ideia:**
  1. Edite `IDEIA.md` com o objetivo, escopo e critérios de pronto do novo ciclo (mantendo `AGENT.md` como constituição de trabalho).
  2. Aponte a pasta de saída desejada usando `--dir` ou a variável de ambiente `GRIOT_DIR`.

---

## Instalação e comandos

### 1. Criar ambiente virtual e instalar dependências

**Windows (PowerShell):**
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

**Linux / macOS:**
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. Configurar variáveis de ambiente

Copie `.env.example` para `.env` e preencha `LLM_API_KEY` com a sua chave do Gemini:

```powershell
Copy-Item .env.example .env
```

```env
LLM_PROVIDER=gemini
LLM_API_KEY=sua_chave_aqui
LLM_MODEL=gemini-3.5-flash-lite
```

*(Opcional: defina `GRIOT_DIR=caminho/da/pasta` no `.env` ou no ambiente para mudar o diretório padrão sem passar `--dir` toda vez.)*

### 3. Comandos principais

```bash
# Ver ajuda e opções do CLI
python -m src.griot.cli --help

# Iniciar o Griot com o diretório padrão (docs/prototipo/)
python -m src.griot.cli

# Iniciar apontando para outro diretório permitido
python -m src.griot.cli --dir sandbox/teste-griot
```

Com `src` no `PYTHONPATH`, o pacote também pode ser executado diretamente como módulo:

```powershell
$env:PYTHONPATH="src"
python -m griot --help
```

---

## Estrutura de arquivos

```text
griot/
├── AGENT.md                  # Regras operacionais fixas e política de segurança do Griot
├── IDEIA.md                  # PRD e escopo do ciclo atual
├── .env.example              # Modelo de configuração de ambiente (sem segredos)
├── requirements.txt          # Dependências Python (google-genai, python-dotenv, pytest)
├── docs/prototipo/           # Diretório padrão de saída do protótipo alvo
└── src/griot/
    ├── cli.py                # Loop de conversa no terminal, argparse (--help/--dir) e retry 503
    ├── contexto.py           # Resolução da raiz do repositório e leitura de AGENT.md e IDEIA.md
    ├── ferramentas.py        # Trava física de escrita e fluxo de aprovação [A] / [E] / [C]
    └── __main__.py           # Ponto de entrada para execução como módulo (python -m griot)
```

---

## Próximos passos (v2+)

- **Interface web local:** painel leve no navegador para revisar diffs lado a lado e aprovar, editar ou cancelar alterações com mais conforto visual.
- **Modo de simulação (`--dry-run`):** avaliar um modo offline/simulado para testar rapidamente o fluxo de proposta, trava física e aprovação sem exigir chave de API.
