# AI Linux VM Terminal (MCP Server)

Servidor independente baseado no padrão **Model Context Protocol (MCP)** que capacita agentes de Inteligência Artificial (Google Antigravity, Claude Code, Cursor, Windsurf, ChatGPT, etc.) a controlar e operar com segurança uma Máquina Virtual Linux (Ubuntu/Debian) executada no VirtualBox via OpenSSH.

---

## 🌟 Principais Recursos

* **Compatibilidade Universal com LLMs**: Implementa o protocolo MCP JSON-RPC 2.0 padrão sobre `stdio`. Funciona com qualquer cliente ou agente compatível com MCP em qualquer máquina.
* **Sandbox Hermética e Segura**: Os comandos Linux solicitados pela IA rodam isolados dentro da VM, sem risco de corromper o sistema operacional hospedeiro (Windows/macOS/Linux).
* **Sessão de Terminal Persistente**: Preserva o diretório de trabalho atual (`cd`), variáveis de ambiente e estado do shell entre execuções sucessivas sem abrir novas conexões do zero.
* **Sem Caminhos ou Credenciais Hardcoded**: Detecção dinâmica do executável `VBoxManage` do VirtualBox e do cliente OpenSSH em qualquer sistema operacional. Parametrização via variáveis de ambiente.
* **Mecanismos de Proteção Ativa**: Validação de tamanho máximo do comando, timeout de execução, truncamento de saídas excessivas e garantia absoluta de que comandos Linux nunca sejam executados no shell do hospedeiro.

---

## 🛠 Ferramentas Disponíveis (MCP Tools)

| Ferramenta | Descrição | Parâmetros Principais |
|---|---|---|
| `vm_status` | Inspeciona o estado da VM no VirtualBox (`running`, `poweroff`), IP e disponibilidade da porta SSH. | `vm_name` (opcional) |
| `vm_start` | Inicia a VM em modo headless e aguarda ativamente a inicialização do serviço SSH. | `vm_name`, `wait_ssh`, `port` |
| `vm_terminal` | Executa comandos no Linux dentro da VM com sessão persistente (`cwd`, variáveis e código de saída). | `command`, `persistent`, `timeout`, `user`, `port` |

---

## 🚀 Instalação e Configuração

### 1. Pré-requisitos
* Python 3.10 ou superior
* Oracle VirtualBox instalado
* Cliente OpenSSH (nativo no Windows 10/11, Linux e macOS)
* Máquina virtual Linux (Ubuntu, Debian, etc.)

### 2. Configuração de Rede Recomendada (VirtualBox)
Para comunicação rápida e sem expor a VM à rede externa, use o **Redirecionamento de Portas (Port Forwarding)** no adaptador NAT:
* **Protocolo**: `TCP`
* **IP do Hospedeiro**: `127.0.0.1`
* **Porta do Hospedeiro**: `2222`
* **IP do Convidado**: *(deixar em branco)*
* **Porta do Convidado**: `22`

---

## ⚙️ Registro no seu Agente de IA

### Google Antigravity (`~/.gemini/config/mcp_config.json`):
```json
{
  "mcpServers": {
    "vm-terminal": {
      "command": "python",
      "args": ["<CAMINHO_DO_REPOSITORIO>/server.py"]
    }
  }
}
```

### Claude Desktop (`claude_desktop_config.json`):
```json
{
  "mcpServers": {
    "vm-terminal": {
      "command": "python",
      "args": ["<CAMINHO_DO_REPOSITORIO>/server.py"]
    }
  }
}
```

---

## 🔐 Variáveis de Ambiente Suportadas

Todas as configurações possuem padrões seguros e podem ser customizadas:

| Variável | Valor Padrão | Descrição |
|---|---|---|
| `VM_NAME` | `Ubuntu-Lab` | Nome da máquina virtual no VirtualBox |
| `VM_HOST` | `127.0.0.1` | Host/IP da VM |
| `VM_SSH_PORT` | `2222` | Porta SSH mapeada da VM |
| `VM_USER` | `ubuntu` | Usuário Linux para login SSH |
| `SSH_KEY_PATH` | *(automático: ~/.ssh/)* | Caminho customizado para a chave privada SSH |
| `ALLOWED_VM_HOSTS` | `127.0.0.1,localhost` | Allowlist de hosts/IPs permitidos para conexões SSH |
| `ALLOW_CUSTOM_SSH_TARGET` | `false` | Quando `false`, rejeita overrides de `host`, `port`, `user` ou `key_path` vindos do LLM |
| `CMD_TIMEOUT_SECONDS` | `60` | Tempo limite padrão por comando |
| `VM_BOOT_TIMEOUT_SECONDS` | `120` | Tempo máximo aguardando o boot e SSH da VM |

---

## 🛡️ Security Model & Threat Boundary

* **Isolamento Host vs. Guest**: Os comandos solicitados pelo agente são encaminhados via OpenSSH para a VM Linux no VirtualBox. Os processos locais (`VBoxManage` e `ssh`) são sempre invocados com lista de argumentos (`shell=False`), evitando injeção de comandos no sistema hospedeiro.
* **Proteção contra SSH Target Pivoting / Prompt Injection**: Por padrão (`ALLOW_CUSTOM_SSH_TARGET=false`), os handlers `vm_terminal`, `vm_status` e `vm_start` rejeitam qualquer tentativa do LLM de sobrescrever `host`, `port`, `user` ou `key_path` para valores diferentes dos defaults configurados no servidor. Mesmo quando habilitado explicitamente (`ALLOW_CUSTOM_SSH_TARGET=true`), o servidor exige:
  * `host` presente em `ALLOWED_VM_HOSTS` (padrão: `127.0.0.1,localhost`);
  * `port` inteiro no intervalo `1..65535`;
  * `user` sem espaços ou prefixo `-` (evita injeção de flags OpenSSH);
  * `key_path` sem segmentos `..` (path traversal) nem bytes nulos.
* **Limites de Execução e Saída**: Comandos acima de `MAX_CMD_LENGTH` (10.000 caracteres) são rejeitados, saídas acima de `MAX_OUTPUT_LENGTH` (50.000 caracteres) são truncadas e timeouts de comando/boot são aplicados.
* **Framing de `stderr` na Sessão Persistente**: No modo `persistent=true`, o servidor unifica `stderr` em `stdout` (`stderr=subprocess.STDOUT`, sinalizado via `"stderr_merged": true` no JSON de resposta) para preservar a ordenação determinística dos sentinelas e evitar deadlocks de pipe. Quando `stdout` e `stderr` separados forem necessários, use `persistent=false`.
* **Trust Boundary do Ambiente de Laboratório**: O cliente SSH utiliza `StrictHostKeyChecking=accept-new` (TOFU) para facilitar uso em VMs locais descartáveis. Em ambientes compartilhados ou com requisitos estritos de autenticidade de host, pré-popule `~/.ssh/known_hosts` e endureça a política OpenSSH conforme o caso de uso.

---

## 🧪 Testes Automatizados

Para validar o funcionamento em qualquer nova máquina:

```bash
python test_vm_tools.py
```
