# Moodle AI Bot (Daemon + CLI)

Daemon local em Python puro (**sem dependências externas / sem `pip install`**) que monitora o **chat pessoal ("consigo mesmo")** de qualquer instalação do **Moodle 4.x** (como o Aprender 3) e responde automaticamente utilizando o agente ou modelo de IA que você escolher.

Também permite **listar, enviar, baixar e remover arquivos** da sua área de **Arquivos Privados** do Moodle diretamente pelo terminal ou através do próprio agente de IA.

---

## Sumário

1. [Pré-requisitos](#pré-requisitos)
2. [Início Rápido](#início-rápido)
3. [Rodando como Daemon (Segundo Plano)](#rodando-como-daemon-segundo-plano)
4. [Usando Outros Agentes e Modelos (Claude, Gemini, Codex, Ollama, APIs)](#usando-outros-agentes-e-modelos)
5. [Comandos no Chat do Moodle e na CLI](#comandos-no-chat-do-moodle-e-na-cli)
6. [Referência de Configuração (`config.json` e `.env`)](#referência-de-configuração)
7. [Segurança e Boas Práticas](#segurança-e-boas-práticas)
8. [Solução de Problemas](#solução-de-problemas)

---

## Pré-requisitos

- **Python 3.8 ou superior** (usa apenas a biblioteca padrão).
- Uma conta em um portal **Moodle** (ex.: `https://aprender3.unb.br` ou o Moodle da sua instituição).
- Pelo menos **um** backend de IA instalado ou uma chave de API:
  - **Agentes CLI**: Antigravity (`agy`), Claude Code (`claude`), Gemini CLI (`gemini`), OpenAI Codex (`codex`), Ollama (`ollama`), ou qualquer CLI customizado.
  - **APIs HTTP diretas**: Anthropic (Claude), OpenAI, OpenRouter, Groq, DeepSeek, LM Studio, etc.

---

## Início Rápido

### 1. Abra a pasta do projeto
```bash
cd moodle-ai-bot
```

### 2. Configure suas credenciais e o agente de IA

**Opção A — Assistente interativo (recomendado):**
```bash
python3 moodle_bot.py init
```
O assistente pede URL do Moodle, usuário, senha (oculta ao digitar), backend/modelo e cria o `config.json` automaticamente com permissão restrita (`chmod 600`).

**Opção B — Copiando o template manualmente:**
```bash
cp config.example.json config.json
chmod 600 config.json
# Edite config.json com suas credenciais e escolha o backend
```

**Opção C — Usando arquivo `.env` ou variáveis de ambiente:**
```bash
cp .env.example .env
chmod 600 .env
# Edite .env com seus dados
```
> **Precedência de configuração:** flags da linha de comando > variáveis de ambiente / `.env` > `config.json` > valores padrão.

### 3. Teste a conexão
```bash
python3 moodle_bot.py status
```
Se tudo estiver certo, o script exibirá seu `userid`, o ID do chat pessoal, as últimas mensagens e seus Arquivos Privados.

### 4. Inicie o bot
Modo interativo no terminal (para testar):
```bash
python3 -u moodle_bot.py watch
```
Agora abra o Moodle, clique no ícone de **Mensagens** (chat) -> abra o **chat consigo mesmo** (seu próprio nome / espaço pessoal) e mande uma mensagem. O bot responderá com o prefixo `[AI]`.

---

## Rodando como Daemon (Segundo Plano)

### Linux e macOS — Script simples (`daemon.sh`)
```bash
chmod +x moodle_bot.py scripts/*.sh

# Iniciar em segundo plano
./scripts/daemon.sh start

# Acompanhar logs em tempo real
./scripts/daemon.sh logs

# Verificar status
./scripts/daemon.sh status

# Reiniciar ou parar
./scripts/daemon.sh restart
./scripts/daemon.sh stop
```
Você pode passar flags extras diretamente para o `start` (sobrescrevendo o `config.json`):
```bash
./scripts/daemon.sh start --backend claude --model sonnet --allow-tools
```

### Linux — Serviço permanente (`systemd --user`)
Para que o bot inicie automaticamente com o sistema e reinicie sozinho em caso de queda:
```bash
./scripts/install_systemd.sh
```
Gerenciamento após instalar:
```bash
systemctl --user status moodle-ai-bot.service
journalctl --user -u moodle-ai-bot.service -f
systemctl --user restart moodle-ai-bot.service
systemctl --user stop moodle-ai-bot.service
```

### macOS — Serviço permanente (`launchd`)
```bash
./scripts/install_launchd.sh          # instala, inicia agora e a cada login
./scripts/install_launchd.sh --24x7   # idem, e o Mac não dorme na tomada
./scripts/install_launchd.sh --dry-run  # só mostra o que seria instalado
./scripts/install_launchd.sh --uninstall  # para e remove o início automático
```
O instalador:
- usa o **Python real**, mesmo que você use pyenv ou asdf (o shim não funciona no launchd). Para escolher outro, rode `PYTHON=/caminho/python3 ./scripts/install_launchd.sh`;
- coloca no `PATH` do serviço a pasta do CLI de IA (`agy`, `claude` etc.) e também `~/.local/bin` e `/opt/homebrew/bin`;
- **recusa** instalar se o bot estiver em `~/Desktop`, `~/Downloads`, `~/Documents` ou no iCloud Drive, porque o macOS (TCC) bloqueia o launchd nessas pastas e o serviço sairia com código 78;
- confere se o serviço subiu e mostra onde está o log (`moodle_bot.log`).

Os arquivos que a IA precisar ler também precisam estar fora dessas pastas: copie-os para o `workspace_dir`.

### Windows (PowerShell)
```powershell
python -u moodle_bot.py watch
```
Para rodar em segundo plano no Windows:
```powershell
Start-Process python -ArgumentList "-u", "moodle_bot.py", "watch" -WindowStyle Hidden
```

---

## Usando Outros Agentes e Modelos

Você pode trocar de agente ou modelo a qualquer momento alterando `backend` e `model` no `config.json` (ou via `--backend` e `--model` na linha de comando).

### 1. Claude Code CLI (`claude`)
Pré-requisito: instalar e autenticar o [Claude Code](https://docs.anthropic.com/en/docs/claude-code) (`claude` no `PATH`).

No `config.json`:
```json
{
  "backend": "claude",
  "model": "sonnet",
  "allow_tools": false
}
```
- **Modelos comuns:** `"sonnet"`, `"opus"`, `"haiku"` ou o ID exato (ex.: `"claude-sonnet-4-5"`). Deixe `""` para usar o padrão da sua conta.
- **Execução pela CLI:**
  ```bash
  python3 -u moodle_bot.py watch --backend claude --model sonnet
  ```
- Se quiser que o Claude crie arquivos, rode scripts e faça upload para os Arquivos Privados do Moodle automaticamente, defina `"allow_tools": true` (adiciona `--dangerously-skip-permissions`).

---

### 2. API direta da Anthropic / Claude (`anthropic-api`)
Não precisa instalar nenhum CLI — usa HTTP direto com a biblioteca padrão do Python (modo somente texto, ideal para servidores leves ou quem quer usar apenas uma API Key).

No `config.json`:
```json
{
  "backend": "anthropic-api",
  "model": "claude-sonnet-4-20250514",
  "api_key": "sk-ant-..."
}
```
> Dica: você pode deixar `"api_key": ""` e exportar `ANTHROPIC_API_KEY` no ambiente ou no `.env`.

---

### 3. Antigravity CLI (`agy`)
Pré-requisito: `agy` instalado e autenticado.

No `config.json`:
```json
{
  "backend": "agy",
  "model": "",
  "allow_tools": true,
  "workspace_dir": "."
}
```
- Deixe `"model": ""` para usar o modelo padrão configurado no `agy`, ou informe um nome suportado por `agy models`.
- `"allow_tools": true` passa `--dangerously-skip-permissions` para permitir leitura/escrita de arquivos, execução de comandos e upload no Moodle em modo headless.

---

### 4. Gemini CLI (`gemini`)
Pré-requisito: `gemini` CLI instalado e autenticado.

No `config.json`:
```json
{
  "backend": "gemini",
  "model": "gemini-2.5-pro",
  "allow_tools": false
}
```
- Com `"allow_tools": true`, o bot adiciona a flag `--yolo`.

---

### 5. OpenAI Codex CLI (`codex`)
Pré-requisito: `codex` CLI instalado e autenticado.

No `config.json`:
```json
{
  "backend": "codex",
  "model": "",
  "allow_tools": false
}
```
- Executa via `codex exec`. Com `"allow_tools": true`, adiciona `--full-auto`.

---

### 6. Modelos Locais com Ollama (`ollama`)
100% local, privado e gratuito. Pré-requisito: [Ollama](https://ollama.com) instalado com o modelo baixado (ex.: `ollama pull llama3.2` ou `ollama pull qwen2.5`).

No `config.json`:
```json
{
  "backend": "ollama",
  "model": "llama3.2"
}
```

---

### 7. Qualquer API compatível com OpenAI (`openai-api`)
Funciona com **OpenAI**, **OpenRouter**, **Groq**, **DeepSeek**, **Together**, **LM Studio** ou **vLLM** local.

**Exemplo OpenAI:**
```json
{
  "backend": "openai-api",
  "model": "gpt-4o-mini",
  "api_base_url": "https://api.openai.com/v1",
  "api_key": "sk-..."
}
```

**Exemplo OpenRouter (acesso a Claude, Gemini, GPT, Llama, etc. com uma única chave):**
```json
{
  "backend": "openai-api",
  "model": "anthropic/claude-sonnet-4",
  "api_base_url": "https://openrouter.ai/api/v1",
  "api_key": "sk-or-..."
}
```

**Exemplo LM Studio local:**
```json
{
  "backend": "openai-api",
  "model": "local-model",
  "api_base_url": "http://localhost:1234/v1",
  "api_key": "lm-studio"
}
```

---

### 8. Agente ou Comando Personalizado (`custom`)
Permite conectar qualquer script ou CLI de IA que exista hoje ou venha a existir.
Use `{prompt}` e `{model}` como placeholders. Se `{prompt}` não estiver presente no comando, o prompt será enviado via `stdin`.

```json
{
  "backend": "custom",
  "model": "meu-modelo",
  "custom_command": "meu-agente-cli --model {model} --prompt {prompt}"
}
```
Ou lendo via `stdin`:
```json
{
  "backend": "custom",
  "custom_command": "/caminho/para/meu_script.sh"
}
```

---

## Comandos no Chat do Moodle e na CLI

### Comandos dentro do chat do Moodle
| Mensagem no chat | Ação |
| :--- | :--- |
| `/ajuda` ou `/help` | Mostra a lista de comandos disponíveis |
| `/status` | Mostra backend ativo, modelo, `allow_tools`, tempo de execução e tamanho da fila |
| `/arquivos` ou `/files` | Lista todos os arquivos da sua área de Arquivos Privados |
| `/recarregar` ou `/reload` | Lê o `config.json` de novo, sem reiniciar o daemon |
| Qualquer outro texto | Enviado ao agente/modelo configurado (respeitando `prefix`, se definido) |

**Confirmação e fila.** Assim que recebe uma mensagem, o bot responde no chat:
`[AI] Recebi sua mensagem e ja estou nela...`, informando quantos pedidos estão na frente.
Os pedidos são resolvidos um de cada vez, em ordem, e ao final chega
`[AI] TERMINEI (levou ~N min). ...`. Pedidos interrompidos por um reinício ficam
salvos em `.moodle_bot_state.json` e são retomados automaticamente.

**Arquivos de outro computador.** Se a mensagem citar o nome de um arquivo que está nos
seus Arquivos Privados (ex.: `C:\Users\Alunos\Desktop\projeto_X` com `projeto_X.zip` enviado),
o bot baixa o arquivo para o `workspace_dir` antes de chamar a IA e descompacta se for `.zip`.
Se a mensagem citar um caminho de outra máquina e nenhum arquivo com esse nome estiver lá,
o bot responde explicando como enviar.

**Mudar a configuração sem reiniciar.** Edite e salve o `config.json`: o bot percebe a
mudança e passa a usar a nova configuração no próximo pedido (um pedido em andamento
termina com a configuração antiga). Também dá para forçar com `/recarregar` no chat ou com
`kill -HUP <pid>`. Se o arquivo tiver um erro de JSON, o bot avisa e continua com a
configuração anterior. Se o usuário ou a senha mudarem, ele faz login de novo. Opções passadas
na linha de comando (`--interval`, `--backend` etc.) continuam valendo depois de recarregar.

**Placeholders no `system_prompt`.** Escreva `{python}`, `{bot}` e `{workspace}` em vez
de caminhos fixos. Na execução, o bot troca pelo Python que o está rodando, pelo caminho
do `moodle_bot.py` e pelo `workspace_dir`. Exemplo: `envie com: {python} {bot} upload NOME`.
O mesmo `config.json` funciona em qualquer máquina.

Para um exemplo de configuração que entrega toda resposta como arquivo nos Arquivos
Privados, veja [`examples/config.agy-arquivos-privados.json`](examples/config.agy-arquivos-privados.json).

### Comandos na linha de comando (CLI)
```bash
# Assistente interativo de configuracao
python3 moodle_bot.py init

# Verificar login, mensagens recentes e Arquivos Privados
python3 moodle_bot.py status

# Iniciar o monitoramento (daemon)
python3 moodle_bot.py watch [--interval 15] [--backend claude] [--model sonnet] [--prefix "!ia"] [--allow-tools | --no-tools] [--timeout 600]

# Enviar uma mensagem manual no seu chat pessoal
python3 moodle_bot.py send "Ola do terminal!"

# Gerenciar Arquivos Privados do Moodle
python3 moodle_bot.py files
python3 moodle_bot.py upload /caminho/do/arquivo.zip
python3 moodle_bot.py download arquivo.zip --dest ./baixados
python3 moodle_bot.py delete arquivo.zip
```

---

## Referência de Configuração

| Chave (`config.json`) | Variável `.env` | Padrão | Descrição |
| :--- | :--- | :--- | :--- |
| `moodle_url` | `MOODLE_URL` | `https://aprender3.unb.br` | URL base do Moodle (sem barra no final) |
| `username` | `MOODLE_USERNAME` | `""` | Usuário ou matrícula do Moodle |
| `password` | `MOODLE_PASSWORD` | `""` | Senha do Moodle |
| `author` | `MOODLE_AUTHOR` | `""` | Nome nos metadados de upload (opcional; detectado automaticamente se vazio) |
| `verify_ssl` | `MOODLE_VERIFY_SSL` | `true` | Valida certificado TLS/SSL (defina `false` apenas se o Moodle da instituição tiver certificado inválido) |
| `backend` | `AI_BACKEND` | `"agy"` | `agy`, `claude`, `gemini`, `codex`, `ollama`, `anthropic-api`, `openai-api` ou `custom` |
| `model` | `AI_MODEL` | `""` | Nome/ID do modelo (vazio = padrão do backend) |
| `agent_bin` | `AI_AGENT_BIN` | `""` | Caminho explícito do binário do agente (opcional; busca no `PATH` automaticamente) |
| `custom_command` | `AI_CUSTOM_COMMAND` | `""` | Comando usado quando `backend="custom"` |
| `api_key` | `AI_API_KEY` | `""` | Chave de API para `openai-api` ou `anthropic-api` |
| `api_base_url` | `AI_API_BASE_URL` | `""` | URL base customizada da API HTTP |
| `allow_tools` | `AI_ALLOW_TOOLS` | `false` | `true` permite que agentes CLI executem comandos, editem arquivos e façam upload no Moodle sem pedir confirmação interativa |
| `workspace_dir` | `AI_WORKSPACE_DIR` | `"."` | Diretório de trabalho onde o agente CLI será executado |
| `interval` | `BOT_INTERVAL` | `15` | Intervalo de polling em segundos (mínimo 3) |
| `timeout` | `BOT_TIMEOUT` | `300` | Tempo máximo de espera (segundos) por resposta da IA |
| `prefix` | `BOT_PREFIX` | `""` | Se definido (ex.: `"!ia"`), o bot só responde mensagens que começam com esse prefixo |
| `bot_tag` | `BOT_TAG` | `"[AI]"` | Tag colocada nas respostas do bot (usada para evitar loop infinito) |
| `history_messages` | `BOT_HISTORY_MESSAGES` | `6` | Quantas mensagens recentes do chat incluir como contexto no prompt (`0` desativa) |
| `max_reply_chars` | `BOT_MAX_REPLY_CHARS` | `4000` | Quebra respostas longas automaticamente em múltiplas mensagens |
| `system_prompt` | `BOT_SYSTEM_PROMPT` | *(padrão PT-BR)* | Instrução base enviada ao agente/modelo |

---

## Segurança e Boas Práticas

1. **Guarde a senha no Keychain, não no `config.json`:**
   ```bash
   python3 moodle_bot.py set-password               # digita a senha (não aparece na tela)
   python3 moodle_bot.py set-password --from-config # move a senha que já está no config.json
   ```
   A senha vai para o Keychain do macOS (Acesso às Chaves, item `moodle-ai-bot:<host do Moodle>`)
   ou, no Linux, para o cofre do sistema via `secret-tool` (libsecret). O campo `password` do
   `config.json` fica vazio e o bot busca a senha no cofre ao iniciar. A senha é passada por stdin,
   nunca na linha de comando. Se `password` estiver preenchido no `config.json` (ou em
   `MOODLE_PASSWORD`), esse valor tem prioridade. O assistente `init` também oferece guardar no cofre.
2. **Nunca compartilhe `config.json` ou `.env`:** ambos estão listados no `.gitignore` para impedir envio acidental para repositórios públicos.
3. **Permissões de arquivo:** mantenha `chmod 600 config.json` (e `.env`) para que apenas o seu usuário do sistema operacional consiga ler suas credenciais.
4. **Atenção ao `allow_tools: true`:**
   - Com `allow_tools: false` (padrão), o bot funciona em modo seguro de perguntas e respostas.
   - Com `allow_tools: true`, o agente CLI recebe permissão automática (`--dangerously-skip-permissions` / `--yolo` / `--full-auto`) para executar comandos e criar/editar arquivos dentro do `workspace_dir`. Ative apenas se confiar totalmente na segurança da sua conta do Moodle e aponte `workspace_dir` para uma pasta dedicada.
5. **Uso de prefixo (`prefix`):** se você usa o chat pessoal do Moodle também para anotações próprias, configure `"prefix": "!ia"` para que o bot só responda quando você chamar explicitamente.

---

## Testes

Os testes usam um Moodle falso: não precisam de rede, de senha nem de IA de verdade.

```bash
python3 -m unittest discover -s tests -v
```

Eles cobrem a confirmação com a posição na fila, a ordem de processamento, a retomada
após reinício, as mensagens `[AI]` ignoradas, a divisão de respostas longas, o download
de arquivos citados e a recuperação de quedas de rede. O GitHub Actions roda os testes
em cada push (Ubuntu e macOS, Python 3.10 e 3.12).

## Solução de Problemas

- **`Executavel 'claude' (ou 'agy') nao encontrado no PATH`**
  - Verifique `which claude` (ou `which agy`). Se o binário estiver em um caminho fora do `PATH` padrão do daemon, informe o caminho absoluto em `"agent_bin"` no `config.json`.
- **`a tool required the "command" permission that headless mode cannot prompt for`**
  - O agente tentou rodar um comando de terminal ou editar um arquivo enquanto `allow_tools` estava `false`. Defina `"allow_tools": true` no `config.json` ou passe `--allow-tools` ao iniciar o `watch`.
- **`Falha na autenticacao no Moodle`**
  - Confira `moodle_url`, `username` e `password`. Se sua instituição usa SSO externo (Shibboleth/Microsoft/Google) sem login direto em `/login/index.php`, o login por formulário padrão do Moodle pode não ser aceito.
- **Erro de certificado SSL (`CERTIFICATE_VERIFY_FAILED`)**
  - Se o servidor Moodle da sua instituição tiver cadeia TLS incompleta, defina `"verify_ssl": false` no `config.json`.
- **`[AVISO] Falha N seguida(s) no polling: The read operation timed out`**
  - Queda passageira de rede ou do Moodle. O bot tenta de novo sozinho com espera crescente (de `interval` até 2 min), refaz o login a cada 3 falhas seguidas e registra `[OK] Conexao restabelecida` quando volta. Leituras repetem até 3 vezes e respostas até 5 vezes; nenhuma mensagem se perde.
- **Respostas cortadas ou demoradas**
  - Aumente `"timeout": 600` para tarefas longas (como análise de vários arquivos ou geração de código).
